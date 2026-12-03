#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 阶段 0 输入发现与 result.json 骨架落盘（确定性、仅标准库）。

职责（只做确定性与诚实降级，不做科学结论）：
  1. 递归扫描 /input，按魔数识别 PDF / PNG / JPEG / 文本，不假设文件名或键名。
  2. 容错读取 case.json（utf-8-sig、BOM、坏 JSON、缺文件），抽取 case_id 与
     output_contract，把契约字段按类型提示填成 null / [] / {}。
  3. 先落盘一版合法 partial 骨架到 /app/output/result.json，并写 /app/work/manifest.json。
  4. 所有列表用固定排序、JSON 用 canonical 序列化（sort_keys、ensure_ascii=False），
     且 result.json 内**不写墙钟时间**，保证同输入两次运行字节一致。

用法：
  python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
退出码：0 表示骨架已写；1 表示无法写任何合法产物。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

# 契约字段的类型提示 → 诚实缺省值。未知类型一律 null，绝不猜测内容。
TYPE_DEFAULTS = {
    "str": None, "string": None, "text": None,
    "list": [], "array": [], "list[str]": [], "str[]": [], "string[]": [],
    "dict": {}, "object": {}, "map": {},
    "number": None, "int": None, "integer": None, "float": None, "num": None,
    "bool": None, "boolean": None,
}

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB，超限跳过并记录


def canonical_dumps(obj: object) -> str:
    """确定性 JSON 序列化：键排序、保留非 ASCII、固定缩进、末尾换行。"""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json(path: str, obj: object) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(canonical_dumps(obj))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_text_file(path: str) -> str:
    """按 utf-8-sig 读文本并容错；二进制内容返回其 repr 前缀的占位文本。"""
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def sniff_kind(path: str) -> str:
    """按魔数识别文件类型；未知按文本尝试。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "unreadable"
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC):
        return "png"
    if head.startswith(JPEG_MAGIC):
        return "jpeg"
    if head[:2] == b"\x00\x00" or head[:4] == b"\xff\xd9":
        return "image"
    # 文本启发式：可解码且控制字符极少
    try:
        head.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary"


def discover_files(input_dir: str, degradations: list[str]):
    """返回按相对路径排序的文件清单；>2MB 文件跳过并记 degradation。"""
    items = []
    if not os.path.isdir(input_dir):
        return items
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            try:
                if os.path.islink(full):
                    continue
                size = os.path.getsize(full)
            except OSError:
                degradations.append("unreadable_path:%s" % full)
                continue
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            if size > MAX_FILE_BYTES:
                degradations.append("file_too_large:%.0fKB:%s" % (size / 1024, rel))
                continue
            try:
                digest = sha256_bytes(open(full, "rb").read())
            except OSError:
                digest = ""
            items.append({
                "relpath": rel,
                "abspath": full,
                "size": size,
                "kind": sniff_kind(full),
                "sha256": digest,
            })
    items.sort(key=lambda d: d["relpath"])
    return items


def normalize_contract(contract):
    """把任意形态的 output_contract 归一为 Ordered dict: field -> 诚实缺省值。"""
    out = {}
    if contract is None:
        return {"answer": None}
    if isinstance(contract, str):
        key = contract.strip() or "answer"
        out[key] = None
        return out
    if isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                out[item] = None
            elif isinstance(item, dict):
                for k, v in item.items():
                    out[str(k)] = default_for_hint(v)
        return out if out else {"answer": None}
    if isinstance(contract, dict):
        for k, v in contract.items():
            out[str(k)] = default_for_hint(v)
        return out if out else {"answer": None}
    return {"answer": None}


def default_for_hint(v):
    if isinstance(v, str):
        hint = v.strip().lower()
        return TYPE_DEFAULTS.get(hint, None)
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {}
    return None


def load_case(input_dir: str):
    """读 case.json；返回 (case_obj|None, error|None)。坏 JSON/缺文件如实标注。"""
    path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(path):
        return None, "missing_case_json:%s" % path
    raw = read_text_file(path).lstrip("\ufeff")
    try:
        return json.loads(raw), None
    except json.JSONDecodeError as exc:
        return None, "bad_json:%s:%s" % (path, exc)


def case_id_of(case):
    if not isinstance(case, dict):
        return "unknown"
    cid = case.get("case_id") or case.get("id") or case.get("caseId")
    if cid is None:
        return "unknown"
    return str(cid)


def build_skeleton(case, contract_norm, case_error, discovered, input_dir):
    """构造顶层骨架。保留元字段先写（case_id 始终为真实 id），契约字段后写；
    契约键与保留元字段同名时改名 contract_<key> 并在 degradations 记录，绝不丢字段。"""
    run_material = json.dumps(
        {"case_error": case_error,
         "contract": contract_norm,
         "files": [(d["relpath"], d["sha256"]) for d in discovered]},
        ensure_ascii=False, sort_keys=True)
    run_id = sha256_bytes(run_material.encode("utf-8"))[:16]

    result = {
        "case_id": case_id_of(case) if isinstance(case, dict) else "unknown",
        "status": "input_error" if case_error else "partial",
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{
            "step": 1,
            "action": "bootstrap_skeleton",
            "detail": "阶段0骨架落盘；case_error=%s" % (case_error or "none"),
            "sha256": "",
        }],
        "errors": [case_error] if case_error else [],
        "degradations": [],
        "limitations": [],
        "run_id": run_id,
        "runtime": {"steps": 1, "budget": {"seconds": 900, "requests": 64}},
    }
    renames = []
    for key, default in contract_norm.items():
        out_key = key
        if key in result:
            out_key = "contract_" + key
            renames.append("%s->%s" % (key, out_key))
        result[out_key] = default
    if renames:
        result["degradations"].append("contract_key_collision:" + ",".join(renames))
    return result, run_id


def run(args) -> int:
    input_dir = args.input
    output_dir = args.output
    work_dir = args.work
    for d in (output_dir, work_dir):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as exc:
            print("cannot_create_dir:%s:%s" % (d, exc), file=sys.stderr)
            return 1

    degradations: list[str] = []
    discovered = discover_files(input_dir, degradations)
    case, case_error = load_case(input_dir)
    contract = (case.get("output_contract") if isinstance(case, dict)
                else None)
    contract_norm = normalize_contract(contract)
    result, run_id = build_skeleton(case, contract_norm, case_error,
                                    discovered, input_dir)

    result_path = os.path.join(output_dir, "result.json")
    try:
        write_json(result_path, result)
    except OSError as exc:
        # 写盘失败：尽力写最小合法产物
        minimal = {"case_id": "unknown", "status": "input_error",
                   "limitations": ["write_failure:%s" % exc]}
        try:
            write_json(result_path, minimal)
        except OSError:
            print("write_failed:%s" % exc, file=sys.stderr)
            return 1
        return 0

    manifest = {
        "run_id": run_id,
        "input_dir": input_dir,
        "case_error": case_error,
        "contract": contract_norm,
        "case_id": case_id_of(case) if isinstance(case, dict) else "unknown",
        "files": discovered,
        "degradations": degradations,
        "created_at_step": 1,
    }
    try:
        write_json(os.path.join(work_dir, "manifest.json"), manifest)
    except OSError as exc:
        print("manifest_write_failed:%s" % exc, file=sys.stderr)
    print("bootstrap ok: case_id=%s status=%s files=%d run_id=%s"
          % (manifest["case_id"], result.get("status"), len(discovered), run_id))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bootstrap.py",
        description="阶段0：发现输入、读取 case.json、落盘 result.json 骨架与 manifest.json（确定性）。")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="产物目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    return p


if __name__ == "__main__":
    sys.exit(run(build_parser().parse_args()))
