#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-reading 编排器（仅标准库）。

职责：发现输入 → 落盘结果骨架 → 定稿校验。读图引擎在 core_impl.py。
调用（相对路径，包根下执行）：
  python3 -B scripts/main.py --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --action discover
  python3 -B scripts/main.py --action skeleton
  python3 -B scripts/main.py --action finalize
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import core_impl  # noqa: E402


def _fix_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_fix_stdio()


# --------------------------------------------------------------------------
# 文件发现（先发现，再假设）
# --------------------------------------------------------------------------

MAGIC_PDF = b"%PDF-"
MAGIC_PNG = b"\x89PNG\r\n\x1a\n"
MAGIC_JPEG = b"\xff\xd8\xff"

TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml"}
TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xls"}


def _read_head(path: str, n: int = 8) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def detect_type(path: str) -> str:
    """按魔数/扩展名识别文件类型，不假设固定文件名。"""
    head = _read_head(path)
    if head.startswith(MAGIC_PDF):
        return "pdf"
    if head.startswith(MAGIC_PNG):
        return "image/png"
    if head.startswith(MAGIC_JPEG):
        return "image/jpeg"
    ext = os.path.splitext(path)[1].lower()
    if ext in TABLE_EXT:
        return "table"
    if ext in TEXT_EXT or path.endswith(("task.md", "case.json")):
        return "text"
    return "unknown"


def walk_input(root: str) -> List[str]:
    out: List[str] = []
    if not os.path.isdir(root):
        return out
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            out.append(os.path.join(dirpath, fn))
    out.sort()
    return out


def discover(root: str) -> Dict[str, Any]:
    files = walk_input(root)
    by_type: Dict[str, List[Dict[str, str]]] = {
        "images": [], "tables": [], "pdfs": [], "text": [], "unknown": [],
    }
    case_path: Optional[str] = None
    task_path: Optional[str] = None
    for f in files:
        t = detect_type(f)
        rel = os.path.relpath(f, root) if os.path.isdir(root) else f
        item = {"path": f, "rel": rel, "type": t}
        if os.path.basename(f).lower() == "case.json":
            case_path = f
        elif os.path.basename(f).lower() == "task.md":
            task_path = f
        if t == "image/png" or t == "image/jpeg":
            by_type["images"].append(item)
        elif t == "table":
            by_type["tables"].append(item)
        elif t == "pdf":
            by_type["pdfs"].append(item)
        elif t == "text":
            by_type["text"].append(item)
        else:
            by_type["unknown"].append(item)
    return {
        "input_root": root,
        "n_files": len(files),
        "case_json": case_path,
        "task_md": task_path,
        "images": by_type["images"],
        "tables": by_type["tables"],
        "pdfs": by_type["pdfs"],
        "text": by_type["text"],
        "unknown": by_type["unknown"],
    }


# --------------------------------------------------------------------------
# 输入解析（容错）
# --------------------------------------------------------------------------

def read_json_tolerant(path: str) -> Tuple[Any, List[str]]:
    """读 JSON，坏编码/坏 JSON 不崩溃，返回 (obj, errors)。"""
    if not os.path.isfile(path):
        return None, ["文件不存在：%s" % path]
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return json.load(fh), []
        except UnicodeDecodeError:
            continue
        except json.JSONDecodeError as e:
            return None, ["JSON 解析失败：%s" % e]
        except OSError as e:
            return None, ["读取失败：%s" % e]
    return None, ["编码无法识别"]


def read_case(case_path: Optional[str]) -> Dict[str, Any]:
    """读 case.json，提取 case_id 与 output_contract（缺省 answer 字段）。"""
    if not case_path:
        return {
            "case_id": "unknown",
            "output_contract": {"answer": None},
            "errors": ["未发现 case.json"],
        }
    obj, errs = read_json_tolerant(case_path)
    if errs or not isinstance(obj, dict):
        return {
            "case_id": "unknown",
            "output_contract": {"answer": None},
            "errors": errs or ["case.json 不是对象"],
        }
    contract = obj.get("output_contract")
    if not isinstance(contract, dict) or not contract:
        contract = {"answer": None}
    return {
        "case_id": str(obj.get("case_id") or "unknown"),
        "output_contract": contract,
        "errors": [],
    }


# --------------------------------------------------------------------------
# 动作实现
# --------------------------------------------------------------------------

def ensure_dir(path: str) -> None:
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as e:
        sys.stderr.write("无法创建目录 %s：%s\n" % (path, e))


def do_discover(args: argparse.Namespace) -> int:
    manifest = discover(args.input)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    ensure_dir(args.work)
    try:
        with open(os.path.join(args.work, "manifest.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
    except OSError as e:
        sys.stderr.write("写 manifest 失败：%s\n" % e)
    return 0


def do_skeleton(args: argparse.Namespace) -> int:
    in_dir_exists = os.path.isdir(args.input)
    files = walk_input(args.input) if in_dir_exists else []
    manifest = discover(args.input) if in_dir_exists else {"case_json": None}
    case_path = manifest.get("case_json")
    case = read_case(case_path)
    # 状态优先级：缺输入目录 > 空目录/缺 case.json > 坏 JSON > 正常
    if not in_dir_exists:
        status = "input_error"
    elif not files:
        status = "insufficient_evidence"
    elif not case_path:
        status = "insufficient_evidence"
    elif case["errors"]:
        status = "input_error"
    else:
        status = "partial"
    skeleton = core_impl.make_skeleton(
        case["case_id"], case["output_contract"], status=status,
        note="阶段0骨架；input=%s；%s" % (args.input,
                                         ";".join(case["errors"]) or "case.json 正常"))
    ensure_dir(args.output)
    out_path = os.path.join(args.output, "result.json")
    try:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(skeleton, fh, ensure_ascii=False, indent=2)
    except OSError as e:
        sys.stderr.write("写 result.json 失败：%s\n" % e)
        return 1
    ensure_dir(args.work)
    try:
        with open(os.path.join(args.work, "case.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"case_id": case["case_id"],
                       "output_contract": case["output_contract"],
                       "errors": case["errors"]}, fh, ensure_ascii=False, indent=2)
    except OSError as e:
        sys.stderr.write("写 work/case.json 失败：%s\n" % e)
    print(json.dumps({"status": status, "result": out_path,
                      "case_id": case["case_id"],
                      "contract_fields": list(case["output_contract"].keys())},
                     ensure_ascii=False))
    return 0


def do_finalize(args: argparse.Namespace) -> int:
    out_path = os.path.join(args.output, "result.json")
    obj, errs = read_json_tolerant(out_path)
    if errs or not isinstance(obj, dict):
        # result.json 缺失或坏：仍写最小合法产物，不让进程崩溃
        obj = core_impl.make_skeleton(
            "unknown", {"answer": None}, status="input_error",
            note="finalize 时 result.json 缺失或损坏，降级为最小合法产物")
        errs = ["result.json 缺失或损坏"]
    required = []
    work_case = os.path.join(args.work, "case.json")
    if os.path.isfile(work_case):
        wc, _ = read_json_tolerant(work_case)
        if isinstance(wc, dict) and isinstance(wc.get("output_contract"), dict):
            required = [k for k in wc["output_contract"]
                        if k not in core_impl.RESERVED_KEYS]
    # 补齐缺失契约字段为 null（原样回填全部键）
    for k in required:
        obj.setdefault(k, None)
    verr = core_impl.validate_result(obj, required_fields=required)
    obj.setdefault("change_log", [])
    if not isinstance(obj.get("change_log"), list):
        obj["change_log"] = []
    obj["change_log"].append({
        "t": core_impl.now_iso(),
        "action": "finalize",
        "note": "校验完成：%s" % ("通过" if not verr else "; ".join(verr)),
    })
    runtime = obj.setdefault("runtime", {})
    if isinstance(runtime, dict):
        runtime["finished_at"] = core_impl.now_iso()
    ensure_dir(args.output)
    try:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
    except OSError as e:
        sys.stderr.write("写 result.json 失败：%s\n" % e)
        return 1
    if verr:
        sys.stderr.write("校验未通过：\n  - " + "\n  - ".join(verr) + "\n")
        return 1
    print(json.dumps({"status": obj.get("status"), "valid": True}, ensure_ascii=False))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="sci-figure-reading 编排器：发现输入 / 落盘骨架 / 定稿校验")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    p.add_argument("--action", default="auto",
                   choices=["auto", "discover", "skeleton", "finalize"],
                   help="auto=discover+skeleton")
    args = p.parse_args(argv)
    if args.action == "discover":
        return do_discover(args)
    if args.action == "skeleton":
        return do_skeleton(args)
    if args.action == "finalize":
        return do_finalize(args)
    # auto：先发现再落骨架
    do_discover(args)
    return do_skeleton(args)


if __name__ == "__main__":
    sys.exit(main())
