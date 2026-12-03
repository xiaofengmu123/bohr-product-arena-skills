#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 输入发现 + 落盘第一版诚实 partial 结果骨架。

用法：
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
    python3 -B scripts/bootstrap.py --help

保证：空输入 / 坏 JSON / 坏编码 / 缺材料 / 写盘失败都不崩溃；
先写 result.json 骨架，再增量改进；重复运行结果一致（确定性）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evidence as ev  # noqa: E402

DEFAULT_CONTRACT = {"answer": None}


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="bootstrap：写 result.json 骨架")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--strict", action="store_true",
                    help="骨架不满足契约时退出码置 1")
    return ap.parse_args(argv)


def load_case(input_dir):
    """读取 case.json；返回 (obj, error, degradation)。

    error 为致命错误（坏 JSON / 非对象）→ input_error；
    degradation 为可降级缺口（缺失，用默认契约继续）。
    """
    path = os.path.join(input_dir, "case.json")
    obj, err = ev.safe_json_load(path)
    if err == "missing":
        return None, None, "case_json:missing_using_default_contract"
    if err:
        return None, "case_json:%s" % err, None
    if not isinstance(obj, dict):
        return None, "case_json:not_object", None
    return obj, None, None


def contract_fields(case_obj):
    """case.json 的 output_contract 全部字段；缺失时缺省 {'answer'}。"""
    if not isinstance(case_obj, dict):
        return dict(DEFAULT_CONTRACT), None
    oc = case_obj.get("output_contract")
    if isinstance(oc, dict) and oc:
        return dict(oc), None
    return dict(DEFAULT_CONTRACT), "output_contract:missing_or_empty"


def build_skeleton(input_dir, work_dir):
    t0 = time.time()
    started = ev.now_iso()
    errors, degradations, limitations = [], [], []

    files, counts = ev.scan_input(input_dir)
    case_obj, case_err, case_deg = load_case(input_dir)
    if case_err:
        errors.append(case_err)
    if case_deg:
        degradations.append(case_deg)

    case_id = ""
    if isinstance(case_obj, dict):
        case_id = str(case_obj.get("case_id") or case_obj.get("id") or "").strip()
    if not case_id:
        case_id = "unknown"

    oc_fields, oc_warn = contract_fields(case_obj)
    if oc_warn:
        degradations.append(oc_warn)

    task_text = ""
    task_path = os.path.join(input_dir, "task.md")
    if os.path.isfile(task_path):
        task_text, _enc, _err = ev.read_text_robust(task_path)
    if not task_text:
        limitations.append("task.md:missing_or_unreadable")

    # 材料：PDF/PNG/JPEG/文本都算，排除契约文件本身
    material_files = [f for f in files
                      if f["rel"] not in ("case.json", "task.md")
                      and f["kind"] in ("pdf", "png", "jpeg", "text")]

    # 超限/二进制/不可读文件显式记录，不静默跳过
    for f in files:
        if f["size"] > ev.MAX_TEXT_FILE:
            limitations.append("oversize:%s(%d)" % (f["rel"], f["size"]))
        if f["kind"] == "binary":
            limitations.append("binary_skipped:%s" % f["rel"])

    has_material = bool(material_files)
    status = ev.classify_status(errors, has_material)

    skeleton = {
        "case_id": case_id,
        "status": status,
    }
    # output_contract 全部字段原样键名回填，缺值 null；未知字段保留
    for key in oc_fields:
        skeleton[key] = None
    skeleton.update({
        "artifacts": {},           # 主产物路径（report.md / full_text.md / params.md ...）
        "sources": [],
        "uncertainty": ev.empty_uncertainty(),
        "pending_human": [],
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
        "change_log": [],
        "runtime": {
            "started_at": started,
            "elapsed_s": round(time.time() - t0, 3),
            "input_files": len(files),
            "material_files": len(material_files),
            "kind_counts": counts,
            "python": sys.version.split()[0],
        },
    })
    ev.append_change_log(skeleton, "bootstrap",
                         detail="skeleton written", status=status)

    manifest = {
        "case_id": case_id,
        "status": status,
        "contract_keys": list(oc_fields.keys()),
        "input_root": input_dir,
        "material_files": [
            {"rel": f["rel"], "kind": f["kind"], "size": f["size"]}
            for f in material_files[:200]
        ],
        "kind_counts": counts,
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
        "ts": ev.now_iso(),
    }
    return skeleton, manifest


def main(argv=None) -> int:
    args = parse_args(argv)
    out_dir, work_dir = args.output, args.work
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    try:
        skeleton, manifest = build_skeleton(args.input, work_dir)
    except Exception as exc:  # noqa: BLE001 —— 任何异常都要落最小合法产物
        skeleton = {
            "case_id": "unknown",
            "status": "input_error",
            "artifacts": {},
            "sources": [],
            "uncertainty": ev.empty_uncertainty(),
            "pending_human": [],
            "errors": ["bootstrap_fatal:%s" % exc],
            "degradations": [],
            "limitations": ["bootstrap_fatal"],
            "change_log": [],
            "runtime": {"started_at": ev.now_iso(), "elapsed_s": 0},
        }
        manifest = {"case_id": "unknown", "status": "input_error",
                    "errors": skeleton["errors"]}

    try:
        ev.atomic_write_json(os.path.join(out_dir, "result.json"), skeleton)
        ev.atomic_write_json(os.path.join(work_dir, "manifest.json"), manifest)
    except OSError as exc:
        print("[bootstrap] write failed: %s" % exc, file=sys.stderr)
        return 2

    runtime = skeleton.get("runtime", {})
    print(json.dumps({
        "case_id": skeleton["case_id"],
        "status": skeleton["status"],
        "contract_keys": list(skeleton.keys()),
        "material_files": runtime.get("material_files", 0),
        "kind_counts": runtime.get("kind_counts", {}),
    }, ensure_ascii=False, indent=2))

    if args.strict and skeleton["status"] == "input_error":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
