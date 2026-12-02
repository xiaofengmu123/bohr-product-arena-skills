#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication Skill 运行时脚手架。

仅依赖 Python 标准库。子命令：
  discover  扫描 /input，发现 case.json、task.md 与材料，写 work/input_manifest.json
  skeleton  依据 case.json 的 output_contract 先落盘一版合法 result.json 骨架
  index     把材料切成带 locator 的证据语料，写 work/evidence_corpus.jsonl

缺省路径：--input /input --output /app/output --work /app/work
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

MAX_FILE = 2 * 1024 * 1024
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib",
}
PDF_EXT = ".pdf"

# 契约缺省回退：题目要求的 Nanopublication 标准结构
CANONICAL_CONTRACT = {
    "assertions": {"type": "array", "description": "原子断言列表"},
    "evidence_map": {"type": "array", "description": "断言到证据的映射（如不并入 assertions）"},
    "answer_summary": {"type": "string", "description": "人类可读摘要"},
}
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "change_log",
    "errors", "degradations", "pending_human", "runtime",
}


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
            found = deep_find(v, keys)
            if found[0] is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = deep_find(item, keys)
            if found[0] is not None:
                return found
    return None, None


def find_case_id(case):
    if isinstance(case, dict):
        for k in ("case_id", "caseId", "caseid"):
            if isinstance(case.get(k), str) and case[k]:
                return case[k]
        for k, v in case.items():
            if k.lower() == "case" and isinstance(v, dict):
                cid = find_case_id(v)
                if cid:
                    return cid
        cid = case.get("id")
        if isinstance(cid, str) and cid:
            return cid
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
    t = spec.get("type", "")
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


def load_manifest(work):
    path = os.path.join(work, "input_manifest.json")
    if os.path.isfile(path):
        text, _ = read_text(path)
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                pass
    return None


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def cmd_discover(args):
    manifest = scan_input(args.input)
    if manifest["case_files"]:
        case_path = os.path.join(args.input, manifest["case_files"][0])
        case, err = read_json(case_path)
        if err:
            manifest["warnings"].append({"reason": err})
        else:
            manifest["case_id"] = find_case_id(case)
            manifest["output_contract"] = normalize_contract(find_output_contract(case))
    os.makedirs(args.work, exist_ok=True)
    manifest["discovered_at"] = utcnow()
    write_json(os.path.join(args.work, "input_manifest.json"), manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


def cmd_skeleton(args):
    manifest = load_manifest(args.work) or scan_input(args.input)
    case_id = manifest.get("case_id")
    contract = manifest.get("output_contract") or {}
    if not contract:
        contract = normalize_contract(CANONICAL_CONTRACT)
        contract.update(manifest.get("output_contract") or {})
    if not case_id:
        if manifest.get("case_files"):
            case_path = os.path.join(args.input, manifest["case_files"][0])
            case, err = read_json(case_path)
            if not err:
                case_id = find_case_id(case)
        if not case_id and manifest.get("case_files"):
            case_id = os.path.splitext(os.path.basename(manifest["case_files"][0]))[0]
    result = build_skeleton(case_id, contract)
    result["_contract_fields"] = sorted(contract.keys())
    os.makedirs(args.output, exist_ok=True)
    write_json(os.path.join(args.output, "result.json"), result)
    print(json.dumps({"case_id": case_id, "status": result["status"],
                      "contract_fields": sorted(contract.keys())}, ensure_ascii=False, indent=2))


def index_text(path, rel):
    text, _reason = read_text(path)
    if text is None:
        return [], [{"file": rel, "reason": "read_failed"}]
    items = []
    lines = text.splitlines()
    blocks = []
    cur, start = [], 1
    for i, ln in enumerate(lines, 1):
        if ln.strip() == "":
            if cur:
                blocks.append((start, i - 1, "\n".join(cur)))
                cur = []
            start = i + 1
        else:
            cur.append(ln)
    if cur:
        blocks.append((start, len(lines), "\n".join(cur)))
    for bi, (s, e, body) in enumerate(blocks, 1):
        body = body.strip()
        if not body:
            continue
        items.append({
            "locator": "%s#b%d" % (rel, bi),
            "source_file": rel,
            "page": None,
            "block": bi,
            "start_line": s,
            "end_line": e,
            "text": body,
        })
    return items, []


def index_pdf(path, rel, work):
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        return [], [{"file": rel, "reason": "pdftotext_not_found",
                     "note": "PDF 无可用文本层工具，建议 OCR 或人工接管"}]
    tmpdir = tempfile.mkdtemp(prefix="np_pdf_", dir=work)
    fullfile = os.path.join(tmpdir, "full.txt")
    try:
        subprocess.run([pdftotext, "-layout", path, fullfile],
                       timeout=180, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
        if not os.path.isfile(fullfile):
            return [], [{"file": rel, "reason": "pdftotext_no_output"}]
        full, _ = read_text(fullfile)
        if full is None:
            return [], [{"file": rel, "reason": "pdftotext_read_failed"}]
        pages = full.split("\f")
        items = []
        for p, ptext in enumerate(pages, 1):
            paras = [b for b in re.split(r"\n\s*\n", ptext) if b.strip()]
            for pi, para in enumerate(paras, 1):
                para = " ".join(para.split())
                if len(para) < 2:
                    continue
                items.append({
                    "locator": "%s#p%d.par%d" % (rel, p, pi),
                    "source_file": rel,
                    "page": p,
                    "block": pi,
                    "start_line": None,
                    "end_line": None,
                    "text": para,
                })
        return items, []
    except Exception as e:  # noqa: BLE001
        return [], [{"file": rel, "reason": "pdftotext_error:" + str(e)}]
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def cmd_index(args):
    manifest = load_manifest(args.work) or scan_input(args.input)
    os.makedirs(args.work, exist_ok=True)
    corpus, warnings = [], []
    for rel in manifest.get("materials", []):
        full = os.path.join(args.input, rel)
        if not os.path.isfile(full):
            warnings.append({"file": rel, "reason": "missing"})
            continue
        if rel.lower().endswith(PDF_EXT):
            items, w = index_pdf(full, rel, args.work)
        else:
            items, w = index_text(full, rel)
        corpus.extend(items)
        warnings.extend(w)
    out = os.path.join(args.work, "evidence_corpus.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for item in corpus:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    manifest["corpus"] = out
    manifest["corpus_size"] = len(corpus)
    manifest["index_warnings"] = warnings
    manifest["indexed_at"] = utcnow()
    write_json(os.path.join(args.work, "input_manifest.json"), manifest)
    print(json.dumps({"corpus": out, "corpus_size": len(corpus),
                      "warnings": warnings}, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--output", default="/app/output")
    common.add_argument("--work", default="/app/work")
    # 允许 --input 等参数放在子命令之前或之后
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("discover", parents=[common], help="扫描输入，写 work/input_manifest.json")
    sub.add_parser("skeleton", parents=[common], help="落盘 result.json 骨架")
    sub.add_parser("index", parents=[common], help="建证据语料 work/evidence_corpus.jsonl")
    args = parser.parse_args(argv)
    if args.command == "discover":
        cmd_discover(args)
    elif args.command == "skeleton":
        cmd_skeleton(args)
    elif args.command == "index":
        cmd_index(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
