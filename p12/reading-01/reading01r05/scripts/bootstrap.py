#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 契约驱动解析的初始化与字段落盘。

职责：
  1. 扫描 /input，识别 PDF（%PDF- 魔数）、图片（PNG/JPEG 魔数）、文本材料。
  2. 读 case.json（utf-8-sig 容错）与 task.md，提取 output_contract。
  3. 写 /app/output/result.json 骨架（status=partial）与 /app/work/manifest.json。
  4. --record 模式：把单个契约字段的值 + 证据合并进 result.json，
     更新 field_states 并追加 change_log（原子写盘，确定性键序）。

仅依赖 Python 标准库。所有脚本相对路径调用，缺省参数指向 /input、/app/output、/app/work。
"""
import argparse
import io
import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone

LEGAL_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
LEGAL_STATES = ("reported", "not_reported", "source_conflict", "extraction_failed", "pending")
PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB


def _now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text(path):
    """按 utf-8-sig 读取文本并容错，坏编码返回 None。"""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, ValueError):
            continue
    return None


def sniff_magic(path):
    """识别文件类型：pdf / png / jpeg / text / unknown。"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return "unknown"
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC):
        return "png"
    if head.startswith(JPEG_MAGIC):
        return "jpeg"
    if head.lstrip().startswith(b"{") or head.lstrip().startswith(b"["):
        return "json"
    return "text"


def scan_input(input_dir):
    """递归扫描输入目录，返回 manifest 与 degraded 记录。"""
    manifest = {"root": input_dir, "files": [], "pdfs": [], "images": [], "texts": []}
    degradations = []
    if not os.path.isdir(input_dir):
        return manifest, [{"kind": "missing_input_dir", "detail": input_dir}]
    for base, _dirs, names in sorted(os.walk(input_dir)):
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, input_dir)
            try:
                size = os.path.getsize(path)
            except OSError:
                degradations.append({"kind": "unreadable", "detail": rel})
                continue
            if size > MAX_FILE_BYTES:
                degradations.append({"kind": "oversized", "detail": rel, "bytes": size})
                continue
            kind = sniff_magic(path)
            entry = {"path": rel, "abs": path, "kind": kind, "bytes": size}
            manifest["files"].append(entry)
            if kind == "pdf":
                manifest["pdfs"].append(entry)
            elif kind in ("png", "jpeg"):
                manifest["images"].append(entry)
            elif kind in ("text", "json"):
                manifest["texts"].append(entry)
    return manifest, degradations


def load_case(input_dir, manifest):
    """读 case.json 与 task.md，返回 (case_dict, contract, errors)。"""
    errors = []
    case_dict = {}
    case_path = None
    for f in manifest["files"]:
        if os.path.basename(f["path"]).lower() == "case.json":
            case_path = f["abs"]
            break
    task_path = os.path.join(input_dir, "task.md")
    task_text = None
    if os.path.isfile(task_path):
        task_text = read_text(task_path)

    if case_path is None:
        errors.append({"kind": "missing_case_json", "detail": "no case.json found"})
        return case_dict, None, errors, task_text

    raw = read_text(case_path)
    if raw is None:
        errors.append({"kind": "bad_encoding", "detail": "case.json"})
        return case_dict, None, errors, task_text
    try:
        case_dict = json.loads(raw)
        if not isinstance(case_dict, dict):
            errors.append({"kind": "bad_json", "detail": "case.json is not a JSON object"})
            case_dict = {}
    except ValueError as exc:
        errors.append({"kind": "bad_json", "detail": "case.json: %s" % exc})

    contract = case_dict.get("output_contract") if isinstance(case_dict, dict) else None
    if contract is None:
        # 缺省契约字段 answer；坏 JSON 时也走此降级，由状态标注。
        contract = {"answer": None}
    if not isinstance(contract, dict):
        contract = {"answer": None}
        errors.append({"kind": "bad_contract", "detail": "output_contract not an object; defaulting to {'answer': None}"})
    return case_dict, contract, errors, task_text


def default_value_for(contract_value):
    """按契约样例/类型给骨架缺省值：null -> null，示例 list -> []，dict -> {}，标量 -> null。"""
    if isinstance(contract_value, list):
        return []
    if isinstance(contract_value, dict):
        return {}
    return None


def infer_value_type(contract_value):
    if isinstance(contract_value, list):
        return "array"
    if isinstance(contract_value, dict):
        return "object"
    if isinstance(contract_value, bool):
        return "boolean"
    if isinstance(contract_value, (int, float)):
        return "number"
    if isinstance(contract_value, str):
        return "string"
    return "unknown"


def build_skeleton(case_dict, contract, manifest, errors, degradations):
    """构造合法结果骨架。status 依据输入完整度诚实判定。"""
    case_id = None
    if isinstance(case_dict, dict):
        case_id = case_dict.get("case_id") or case_dict.get("id") or case_dict.get("caseId")
    if case_id is None:
        case_id = "unknown"

    result = {
        "case_id": str(case_id),
        "status": "partial",
        "field_states": {},
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "errors": list(errors),
        "degradations": list(degradations),
        "limitations": [],
        "change_log": [],
        "runtime": {
            "budget_seconds": 900,
            "model_requests": 64,
            "started_at": _utcnow(),
            "finished_at": None,
        },
    }
    # 契约字段顶层级联，键序固定（确定性）。
    for key in sorted(contract.keys()):
        result[key] = default_value_for(contract[key])
        result["field_states"][key] = {
            "state": "pending",
            "value_type": infer_value_type(contract[key]),
            "locators": [],
            "quotes": [],
            "note": "",
        }

    has_material = bool(manifest["files"])
    case_json_broken = any(e["kind"] in ("missing_case_json", "bad_json") for e in errors)
    if not has_material:
        # 空输入优先级最高：即使同时缺 case.json 也按材料不足处理。
        result["status"] = "insufficient_evidence"
        result["uncertainty"]["not_reported"].append("input directory contains no readable files")
        result["limitations"].append("empty_input")
    elif not manifest["pdfs"] and not manifest["images"] and not manifest["texts"]:
        result["status"] = "insufficient_evidence"
        result["limitations"].append("no_pdf_image_or_text_material")
    elif case_json_broken:
        # 有材料但 case.json 缺失或坏 JSON：契约无法读取，如实标注。
        result["status"] = "input_error"
        result["limitations"].append("case_json_unavailable")
    result["change_log"].append({
        "t": _now(),
        "action": "init",
        "field": None,
        "status": result["status"],
        "detail": "bootstrap skeleton written; contract keys=%s" % sorted(contract.keys()),
    })
    return result


def atomic_write_json(path, payload):
    """先写临时文件再 rename，保证不留下半截 JSON。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)


def load_existing_result(output_dir):
    path = os.path.join(output_dir, "result.json")
    if not os.path.isfile(path):
        return None, path
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f), path
    except (ValueError, OSError):
        return None, path


def record_field(result, field_payload):
    """把 --field 的 JSON 合并进 result，更新 field_states 并追加 change_log。

    field_payload 结构（示例）：
      {"field": "answer", "value": "..."}
      或 {"answer": "..."}（无 field 键时取唯一键）
      可选：value_locator / value_quote / locators / quotes / state / note
    缺失值 -> state=not_reported；有值 -> state=reported（除非显式指定）。
    """
    payload = dict(field_payload)
    if "field" in payload:
        key = payload.pop("field")
        if "value" in payload:
            payload[key] = payload.pop("value")
    else:
        # 无 field 键：优先取名为契约字段的键。
        contract_keys = set(result.get("field_states", {}).keys())
        cands = [k for k in payload if k in contract_keys]
        if len(cands) == 1:
            key = cands[0]
        elif len(cands) > 1:
            key = cands[0]  # 确定性：按输入键序取第一个契约字段
        else:
            key = next((k for k in payload if not k.startswith(("_", "locator", "quote", "state", "note"))), None)
            if key is None:
                raise ValueError("cannot determine target field; pass 'field' key explicitly")

    if key not in result.get("field_states", {}):
        raise ValueError("unknown contract field: %r (contract keys: %s)"
                         % (key, sorted(result["field_states"].keys())))

    value = payload.get(key)
    locators = payload.get("locators") or []
    quotes = payload.get("quotes") or []
    if payload.get("value_locator"):
        locators = list(locators) + [payload["value_locator"]]
    if payload.get("value_quote"):
        quotes = list(quotes) + [payload["value_quote"]]
    if payload.get("locator"):
        locators = list(locators) + [payload["locator"]]
    if payload.get("quote"):
        quotes = list(quotes) + [payload["quote"]]
    # 支持 <field>_locator / <field>_quote / <field>_state / <field>_note 缩写形式。
    if payload.get(key + "_locator"):
        locators = list(locators) + [payload[key + "_locator"]]
    if payload.get(key + "_quote"):
        quotes = list(quotes) + [payload[key + "_quote"]]
    if payload.get(key + "_note") and not payload.get("note"):
        payload["note"] = payload[key + "_note"]

    explicit_state = payload.get("state") or payload.get(key + "_state")
    if explicit_state is not None:
        state = explicit_state
    elif value is None:
        state = "not_reported"
    else:
        state = "reported"
    if state not in LEGAL_STATES:
        state = "pending"

    result[key] = value
    fs = result["field_states"][key]
    fs["state"] = state
    fs["locators"] = locators
    fs["quotes"] = quotes
    fs["note"] = payload.get("note", fs.get("note", ""))

    # 同步 sources（去重，确定性键序）。
    for loc, quote in zip(locators, quotes):
        if loc or quote:
            src = {"locator": loc, "quote": quote}
            if src not in result["sources"]:
                result["sources"].append(src)

    # 状态登记到 uncertainty。
    if state == "not_reported":
        un = result["uncertainty"]["not_reported"]
        if key not in un:
            un.append(key)
    elif state == "source_conflict":
        un = result["uncertainty"]["conflicts"]
        if key not in un:
            un.append(key)
    elif state == "extraction_failed":
        un = result["uncertainty"]["low_confidence"]
        if key not in un:
            un.append(key)

    result["change_log"].append({
        "t": _now(),
        "action": "record",
        "field": key,
        "status": state,
        "detail": payload.get("detail", ""),
    })
    return result, key, state


def main(argv=None):
    ap = argparse.ArgumentParser(description="bootstrap / record for sci-pdf-contract-reader")
    ap.add_argument("--input", default="/input", help="input dir (default /input)")
    ap.add_argument("--output", default="/app/output", help="output dir (default /app/output)")
    ap.add_argument("--work", default="/app/work", help="work dir (default /app/work)")
    ap.add_argument("--record", action="store_true", help="merge a field value instead of full init")
    ap.add_argument("--field", default=None, help="JSON payload describing one field record")
    args = ap.parse_args(argv)

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    if args.record:
        result, result_path = load_existing_result(args.output)
        if result is None:
            print("ERROR: result.json missing; run bootstrap without --record first", file=sys.stderr)
            return 1
        if not args.field:
            print("ERROR: --field JSON is required with --record", file=sys.stderr)
            return 1
        try:
            payload = json.loads(args.field)
            if not isinstance(payload, dict):
                raise ValueError("field payload must be a JSON object")
        except ValueError as exc:
            print("ERROR: bad --field JSON: %s" % exc, file=sys.stderr)
            return 1
        try:
            result, key, state = record_field(result, payload)
        except ValueError as exc:
            print("ERROR: %s" % exc, file=sys.stderr)
            return 1
        atomic_write_json(result_path, result)
        print("recorded field=%r state=%s" % (key, state))
        return 0

    # 全量初始化。
    manifest, degradations = scan_input(args.input)
    case_dict, contract, errors, _task = load_case(args.input, manifest)
    if contract is None:
        contract = {"answer": None}
    result = build_skeleton(case_dict, contract, manifest, errors, degradations)

    manifest_path = os.path.join(args.work, "manifest.json")
    atomic_write_json(manifest_path, manifest)
    result_path = os.path.join(args.output, "result.json")
    atomic_write_json(result_path, result)
    print("wrote skeleton status=%s contract_keys=%s to %s"
          % (result["status"], sorted(contract.keys()), result_path))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # 兜底：不崩溃，尽力输出最小合法产物。
        print("FATAL bootstrap: %s" % exc, file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
