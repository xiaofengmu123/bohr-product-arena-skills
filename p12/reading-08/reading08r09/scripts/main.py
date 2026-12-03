#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopub Lite 运行时脚手架（仅依赖 Python 标准库）。

子命令：
  discover  扫描 /input，发现 case.json/task.md/材料，写 work/input_manifest.json
  skeleton  依据 case.json 的 output_contract 落盘一版合法 result.json 骨架
  index     把材料切成带 locator 的证据语料，写 work/evidence_corpus.jsonl
  validate  校验 result.json 的合法性与契约完整性，写 work/validation_report.json

缺省路径：--input /input --output /app/output --work /app/work
退出码：0=通过；非 0=需修复的硬错误（材料为空/坏 JSON 等按降级处理，仍为 0）。
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

MAX_FILE = 2 * 1024 * 1024
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib",
}
PDF_EXT = ".pdf"

# 契约缺省回退：题目要求的 Nanopublication 标准结构
CANONICAL_CONTRACT = {
    "assertions": {"type": "array", "items": {"type": "object"},
                   "description": "原子断言列表"},
    "evidence_map": {"type": "array", "items": {"type": "object"},
                     "description": "断言 id 到证据片段的映射（如不并入 assertions）"},
    "answer_summary": {"type": "string", "description": "人类可读的结论摘要"},
}
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "change_log",
    "errors", "degradations", "pending_human", "runtime",
}
ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 容错读取；超限返回 (None, reason)。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_exceeded"
    except OSError:
        return None, "stat_failed"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError:
            return None, "read_failed"
    return None, "decode_failed"


def read_json(path):
    """坏 JSON 降级：返回 (obj, None) 或 (None, err)。"""
    text, reason = read_text(path)
    if text is None:
        return None, "read_failed:" + reason
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, "bad_json:" + str(e)


def deep_find(obj, keys):
    """递归查找 dict/list 中首个匹配键（大小写不敏感）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in keys:
                return v, k
        for v in obj.values():
            found, key = deep_find(v, keys)
            if found is not None:
                return found, key
    elif isinstance(obj, list):
        for item in obj:
            found, key = deep_find(item, keys)
            if found is not None:
                return found, key
    return None, None


def find_case_id(case):
    if not isinstance(case, dict):
        return None
    for k in ("case_id", "caseId", "caseid"):
        v = case.get(k)
        if isinstance(v, str) and v:
            return v
    for k, v in case.items():
        if k.lower() == "case" and isinstance(v, dict):
            cid = find_case_id(v)
            if cid:
                return cid
    v = case.get("id")
    if isinstance(v, str) and v:
        return v
    return None


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract"})
    return raw


def normalize_contract(raw):
    """把契约规范化为 {field: {type: ...}}。"""
    fields = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                fields[k] = v
            elif isinstance(v, str):
                fields[k] = {"type": v}
            else:
                fields[k] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[name] = item
    return fields


def default_for(spec):
    spec = spec or {}
    t = str(spec.get("type", "")).lower()
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def build_skeleton(case_id, contract):
    result = {"case_id": case_id, "status": "partial"}
    for k, spec in contract.items():
        if k in RESERVED_KEYS:
            continue
        result[k] = default_for(spec)
    result["sources"] = []
    result["uncertainty"] = []
    result["errors"] = []
    result["degradations"] = []
    result["pending_human"] = []
    result["change_log"] = [{
        "ts": utcnow(),
        "step": "skeleton",
        "action": "partial_skeleton_written",
        "note": "先落盘的合法骨架；分析完成后回填并改 status",
    }]
    return result


def write_json(path, obj):
    """写盘失败降级：写最小合法 JSON 到同路径。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        return None
    except OSError as e:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "case_id": obj.get("case_id", "unknown"),
                    "status": "input_error",
                    "errors": [{"reason": "write_failed:" + str(e)}],
                }, f, ensure_ascii=False, indent=2)
                f.write("\n")
        except OSError:
            pass
        return "write_failed:" + str(e)


def scan_input(root):
    manifest = {"root": root, "case_files": [], "task_files": [],
                "materials": [], "warnings": []}
    if not os.path.isdir(root):
        manifest["warnings"].append({"reason": "input_dir_missing"})
        return manifest
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            low = fn.lower()
            if low == "case.json":
                manifest["case_files"].append(rel)
                continue
            if low in ("task.md", "task.txt"):
                manifest["task_files"].append(rel)
                continue
            try:
                if os.path.getsize(full) > MAX_FILE:
                    manifest["warnings"].append({"file": rel, "reason": "size_exceeded"})
                    continue
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
                continue
            if low.endswith(PDF_EXT) or os.path.splitext(low)[1] in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


def split_paragraphs(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    parts = re.split(r"\n[ \t]*\n+", text)
    return [p.strip() for p in parts if p.strip()]


def pdf_to_text(path, binary="pdftotext"):
    """尝试抽取 PDF 文本层；失败返回 (None, reason)。"""
    try:
        proc = subprocess.run(
            [binary, "-layout", path, "-"],
            capture_output=True, timeout=120,
        )
        if proc.returncode == 0 and proc.stdout:
            text = proc.stdout.decode("utf-8", "replace")
            if text.strip():
                return text, "pdftotext"
        return None, "pdftotext_empty"
    except FileNotFoundError:
        return None, "pdftotext_missing"
    except subprocess.TimeoutExpired:
        return None, "pdftotext_timeout"
    except OSError as e:
        return None, "pdf_failed:" + str(e)


def index_paragraphs(text, rel, page=None):
    entries = []
    for i, para in enumerate(split_paragraphs(text), 1):
        loc = f"{rel}#p{page}.par{i}" if page else f"{rel}#par{i}"
        entries.append({"file": rel, "locator": loc, "text": para})
    return entries


def build_corpus(root, manifest, work):
    corpus_path = os.path.join(work, "evidence_corpus.jsonl")
    degradations = []
    os.makedirs(work, exist_ok=True)
    with open(corpus_path, "w", encoding="utf-8") as out:
        for rel in manifest["materials"]:
            full = os.path.join(root, rel)
            if rel.lower().endswith(PDF_EXT):
                text, method = pdf_to_text(full)
                if text is None:
                    degradations.append({"file": rel, "reason": method})
                    continue
                entries = []
                for pno, page_text in enumerate(text.split("\f"), 1):
                    entries.extend(index_paragraphs(page_text, rel, pno))
            else:
                text, reason = read_text(full)
                if text is None:
                    degradations.append({"file": rel, "reason": reason})
                    continue
                entries = index_paragraphs(text, rel)
            for e in entries:
                out.write(json.dumps(e, ensure_ascii=False) + "\n")
    return corpus_path, degradations


def load_contract(work, case):
    path = os.path.join(work, "contract.json")
    if os.path.isfile(path):
        obj, err = read_json(path)
        if obj is not None and isinstance(obj, dict):
            return obj
    contract = normalize_contract(find_output_contract(case))
    if not contract:
        contract = CANONICAL_CONTRACT
    return contract


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------

def cmd_discover(args):
    manifest = scan_input(args.input)
    os.makedirs(args.work, exist_ok=True)
    write_json(os.path.join(args.work, "input_manifest.json"), manifest)
    print(f"discover: {len(manifest['case_files'])} case, "
          f"{len(manifest['task_files'])} task, "
          f"{len(manifest['materials'])} materials, "
          f"{len(manifest['warnings'])} warnings")
    return 0


def cmd_skeleton(args):
    case, err = None, None
    manifest_path = os.path.join(args.work, "input_manifest.json")
    if os.path.isfile(manifest_path):
        manifest, _ = read_json(manifest_path)
    else:
        manifest = scan_input(args.input)
    case_files = (manifest or {}).get("case_files", []) or []
    if case_files:
        case, err = read_json(os.path.join(args.input, case_files[0]))
    else:
        err = "case_json_missing"

    errors = []
    degradations = []
    contract = {}

    if err is not None:
        case_id = "unknown"
        status = "input_error"
        errors.append({"reason": err})
    elif not isinstance(case, dict):
        case_id = "unknown"
        status = "input_error"
        errors.append({"reason": "case_not_object"})
    else:
        case_id = find_case_id(case) or "unknown"
        raw_contract = find_output_contract(case)
        contract = normalize_contract(raw_contract)
        status = "partial"
        if not contract:
            contract = CANONICAL_CONTRACT
            degradations.append({"reason": "output_contract_missing",
                                 "note": "回退标准断言结构 assertions/evidence_map/answer_summary"})

    result = build_skeleton(case_id, contract)
    if status != "partial":
        result["status"] = status
    result["errors"].extend(errors)
    result["degradations"].extend(degradations)
    result["change_log"].append({
        "ts": utcnow(), "step": "skeleton", "action": "contract_resolved",
        "note": f"{len(contract)} contract fields; fallback={not contract}",
    })
    write_json(os.path.join(args.output, "result.json"), result)
    write_json(os.path.join(args.work, "contract.json"), contract)
    print(f"skeleton: case_id={case_id} status={result['status']} "
          f"fields={len(contract)}")
    return 0


def cmd_index(args):
    manifest_path = os.path.join(args.work, "input_manifest.json")
    manifest, _ = read_json(manifest_path)
    if manifest is None:
        manifest = scan_input(args.input)
        write_json(manifest_path, manifest)
    corpus_path, degradations = build_corpus(args.input, manifest, args.work)
    count = 0
    try:
        with open(corpus_path, "r", encoding="utf-8") as f:
            count = sum(1 for _ in f)
    except OSError:
        pass
    manifest["index"] = {"corpus": corpus_path, "entries": count,
                         "degradations": degradations}
    write_json(manifest_path, manifest)
    print(f"index: {count} corpus entries, {len(degradations)} degradations")
    return 0


def cmd_validate(args):
    result_path = os.path.join(args.output, "result.json")
    issues = []
    result, err = read_json(result_path)
    if result is None:
        report = {"ok": False, "issues": [{"reason": err or "result_missing"}]}
        write_json(os.path.join(args.work, "validation_report.json"), report)
        print("validate: FAIL " + str(err))
        return 1
    if not isinstance(result, dict):
        issues.append({"reason": "result_not_object"})
    else:
        if not (isinstance(result.get("case_id"), str) and result.get("case_id")):
            issues.append({"reason": "missing_case_id"})
        if result.get("status") not in ALLOWED_STATUS:
            issues.append({"reason": "bad_status", "value": result.get("status")})
        # 契约字段回填检查
        case, _ = read_json(os.path.join(args.input, "case.json"))
        contract = load_contract(args.work, case if isinstance(case, dict) else {})
        missing = [k for k in contract if k not in result]
        if missing:
            issues.append({"reason": "missing_contract_fields", "fields": missing})
        # 断言结构抽查
        assertions = result.get("assertions") or []
        for a in assertions:
            if not isinstance(a, dict):
                continue
            for req in ("assertion_id", "text", "subject", "relation", "object"):
                if not a.get(req):
                    issues.append({"reason": "assertion_missing_field",
                                   "assertion_id": a.get("assertion_id"),
                                   "field": req})
            ev = a.get("evidence") or {}
            for req in ("quote", "locator"):
                if not ev.get(req):
                    issues.append({"reason": "evidence_missing_field",
                                   "assertion_id": a.get("assertion_id"),
                                   "field": req})
    gate = bool(result) and isinstance(result, dict) \
        and isinstance(result.get("case_id"), str) and result.get("case_id") \
        and result.get("status") in ALLOWED_STATUS
    report = {"ok": gate, "issues": issues, "checked_at": utcnow()}
    write_json(os.path.join(args.work, "validation_report.json"), report)
    print(f"validate: gate={'ok' if gate else 'fail'} "
          f"(issues={len(issues)})")
    return 0 if gate else 1


def build_parser():
    # 公共选项同时挂在主解析器与每个子命令上，两种调用顺序都可用：
    #   main.py discover --input X  或  main.py --input X discover
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--output", default="/app/output")
    common.add_argument("--work", default="/app/work")
    p = argparse.ArgumentParser(description="Nanopub Lite 运行时脚手架",
                                parents=[common])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("discover", parents=[common], help="扫描 /input 写 input_manifest.json")
    sub.add_parser("skeleton", parents=[common], help="落盘 result.json 骨架")
    sub.add_parser("index", parents=[common], help="建 evidence_corpus.jsonl")
    sub.add_parser("validate", parents=[common], help="校验 result.json")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {
        "discover": cmd_discover,
        "skeleton": cmd_skeleton,
        "index": cmd_index,
        "validate": cmd_validate,
    }
    try:
        return handlers[args.cmd](args)
    except Exception as e:  # 任何意外都尽量留下可解析产物
        try:
            write_json(os.path.join(args.output, "result.json"), {
                "case_id": "unknown", "status": "input_error",
                "errors": [{"reason": "unhandled:" + str(e)}],
                "sources": [], "uncertainty": [], "change_log": [],
                "degradations": [], "pending_human": [],
            })
        except OSError:
            pass
        print("error: " + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
