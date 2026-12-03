#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopub 断言抽取 Skill 的确定性脚手架。

仅依赖 Python 标准库。子命令：
  discover  扫描 /input，发现 case.json、task.md 与材料，写 work/input_manifest.json
  skeleton  依据 case.json 的 output_contract 先落盘合法 result.json 骨架
  index     把材料切成带稳定 locator 的证据语料，写 work/evidence_corpus.jsonl
  check     轻量结构门禁：result.json 可解析且含 case_id/status

缺省路径：--input /input --output /app/output --work /app/work

设计原则：
  - 确定性：无随机数、无网络、同输入同输出（change_log.ts 与 runtime 除外，属时间戳）。
  - 容错：UTF-8-sig 优先、坏 JSON/坏编码降级、>2MB 跳过、PDf 无文本层标记 extraction_failed。
  - 契约忠实：output_contract 全部键原样回填，不改名、不删未知键。
"""
from __future__ import annotations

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

# 本 Skill 自身产物的文件名：扫描输入时跳过，避免把 work/output 误当材料造成自污染
ARTIFACT_NAMES = {
    "result.json", "input_manifest.json", "index_manifest.json",
    "evidence_corpus.jsonl", "validation_report.json",
}

RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "change_log",
    "errors", "degradations", "pending_human", "runtime",
    "quality_metrics", "validation",
}

# 契约缺省回退：题目要求的 Nanopublication 标准结构
CANONICAL_CONTRACT = {
    "assertions": {"type": "array", "description": "原子断言列表"},
    "evidence_map": {"type": "array", "description": "断言到证据的映射（若未并入 assertions）"},
    "answer_summary": {"type": "string", "description": "人类可读摘要"},
}


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# 读取容错
# ---------------------------------------------------------------------------

def read_text(path: str, max_bytes: int = MAX_FILE):
    """UTF-8-sig 容错读取；超限/失败返回 (None, reason)。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_exceeded"
    except OSError:
        return None, "stat_failed"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), enc
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError:
            return None, "read_failed"
    return None, "decode_failed"


def read_json(path: str):
    """坏 JSON 降级：返回 (obj, None) 或 (None, err)。"""
    text, reason = read_text(path)
    if text is None:
        return None, "read_failed:" + reason
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad_json:" + str(exc)


def write_json(path: str, obj) -> str:
    """写 JSON；失败返回错误串，成功返回空串。"""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        return ""
    except OSError as exc:
        return "write_failed:" + str(exc)


# ---------------------------------------------------------------------------
# 递归查找与契约解析
# ---------------------------------------------------------------------------

def deep_find(obj, keys):
    """递归查找 dict/list 中首个匹配键（大小写不敏感）。返回 (value, key)。"""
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


def find_case_id(case) -> str:
    if not isinstance(case, dict):
        return ""
    for k in ("case_id", "caseId", "caseid"):
        val = case.get(k)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for k, v in case.items():
        if k.lower() == "case" and isinstance(v, dict):
            cid = find_case_id(v)
            if cid:
                return cid
    val = case.get("id")
    if isinstance(val, str) and val.strip():
        return val.strip()
    return ""


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract", "output_contract_fields"})
    return raw


def normalize_contract(raw) -> dict:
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
                if isinstance(name, str) and name:
                    fields[name] = item
    return fields


def default_for(spec) -> object:
    spec = spec or {}
    t = spec.get("type", "")
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def build_skeleton(case_id: str, contract: dict, manifest: dict) -> dict:
    result = {"case_id": case_id or "", "status": "partial"}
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

    # 无材料 / 无 case 的早期降级
    if not manifest.get("materials") and not manifest.get("task_files"):
        result["status"] = "insufficient_evidence"
        result["pending_human"].append(
            "输入目录未发现任何科研材料（PDF/文本）；请提供论文全文或文本层。")
    elif not manifest.get("case_files"):
        result["status"] = "input_error"
        result["errors"].append("input_error:未找到 case.json，无法确定 output_contract。")
    return result


# ---------------------------------------------------------------------------
# discover：扫描输入
# ---------------------------------------------------------------------------

def scan_input(root: str) -> dict:
    manifest = {
        "root": root, "case_files": [], "task_files": [],
        "materials": [], "warnings": [],
    }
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
            if low in ARTIFACT_NAMES:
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


def load_manifest(work: str) -> dict:
    path = os.path.join(work, "input_manifest.json")
    obj, err = read_json(path)
    if obj is None:
        return {"root": "", "case_files": [], "task_files": [],
                "materials": [], "warnings": [{"reason": "manifest_missing"}]}
    return obj


def cmd_discover(args) -> int:
    manifest = scan_input(args.input)
    err = write_json(os.path.join(args.work, "input_manifest.json"), manifest)
    if err:
        log(err)
        return 1
    log("discover ok: %d material(s), %d case file(s), %d warning(s)"
        % (len(manifest["materials"]), len(manifest["case_files"]), len(manifest["warnings"])))
    return 0


def cmd_skeleton(args) -> int:
    manifest = scan_input(args.input)
    write_json(os.path.join(args.work, "input_manifest.json"), manifest)

    case = {}
    case_path = os.path.join(args.input, "case.json")
    if manifest["case_files"]:
        case_path = os.path.join(args.input, manifest["case_files"][0])
    case_exists = os.path.isfile(case_path)
    case, case_err = read_json(case_path)
    case_id = ""
    contract = {}
    degradations = []
    if case is None:
        degradations.append("case_json_unreadable:" + (case_err or "unknown"))
    else:
        case_id = find_case_id(case)
        contract = normalize_contract(find_output_contract(case))

    if not contract:
        contract = dict(CANONICAL_CONTRACT)
        degradations.append("output_contract_missing:回退标准断言结构")

    result = build_skeleton(case_id, contract, manifest)
    result["degradations"].extend(degradations)
    has_content = bool(manifest.get("materials") or manifest.get("task_files"))
    if case is None and (case_exists or has_content):
        # 有材料但 case.json 缺失/坏，属输入错误；完全空输入保持 insufficient_evidence
        result["status"] = "input_error"
        result["errors"].append("input_error:case.json 不可用：" + (case_err or "missing"))
    err = write_json(os.path.join(args.output, "result.json"), result)
    if err:
        # 写盘失败：降级为最小合法 JSON，进程不崩溃
        minimal = {"case_id": case_id, "status": "input_error",
                   "errors": [err], "change_log": []}
        write_json(os.path.join(args.output, "result.json"), minimal)
        log(err)
        return 1
    log("skeleton ok: status=%s, contract_fields=%d" % (result["status"], len(contract)))
    return 0


# ---------------------------------------------------------------------------
# index：证据语料
# ---------------------------------------------------------------------------

def extract_pdf_text(pdf_path: str, work: str):
    """用 pdftotext 抽取；写临时 txt 再读回（避免捕获 stdio 的命名管道限制）。"""
    exe = None
    for cand in ("pdftotext",):
        import shutil as _sh
        if _sh.which(cand):
            exe = cand
            break
    if exe is None:
        return None, "pdftotext_missing"
    try:
        outdir = os.path.join(work, "extracted")
        os.makedirs(outdir, exist_ok=True)
        out = os.path.join(outdir, os.path.basename(pdf_path) + ".txt")
        proc = subprocess.run(
            [exe, "-enc", "UTF-8", pdf_path, out],
            capture_output=True, timeout=180)
        if proc.returncode != 0:
            tail = (proc.stderr or b"").decode("utf-8", "ignore")[:200]
            return None, "pdftotext_failed:" + tail
        text, reason = read_text(out)
        if text is None:
            return None, "read_extracted_failed:" + reason
        if not text.strip():
            return None, "no_text_layer"
        return text, None
    except Exception as exc:  # noqa: BLE001
        return None, "pdftotext_error:" + str(exc)[:200]


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def split_blocks(text: str, rel: str, is_pdf: bool) -> list:
    """按页(\f)与空行切块，返回 locator 稳定的段落块。"""
    blocks = []
    if is_pdf:
        pages = text.split("\f")
    else:
        pages = [text]
    for page_idx, page in enumerate(pages, start=1):
        paras = [p.strip() for p in re.split(r"\n\s*\n", page)]
        paras = [p for p in paras if p]
        for para_idx, para in enumerate(paras, start=1):
            locator = "%s#p%d.par%d" % (rel, page_idx, para_idx) if is_pdf else "%s#par%d" % (rel, para_idx)
            blocks.append({
                "locator": locator,
                "source": rel,
                "page": page_idx if is_pdf else None,
                "para": para_idx,
                "text": para,
                "char_len": len(para),
            })
    return blocks


def cmd_index(args) -> int:
    manifest = load_manifest(args.work)
    os.makedirs(args.work, exist_ok=True)
    corpus_path = os.path.join(args.work, "evidence_corpus.jsonl")
    summary = {"sources": [], "blocks": 0, "warnings": []}
    blocks = []

    for rel in manifest.get("materials", []):
        full = os.path.join(args.input, rel)
        low = rel.lower()
        if low.endswith(PDF_EXT):
            text, reason = extract_pdf_text(full, args.work)
            if text is None:
                summary["warnings"].append({"file": rel, "reason": reason,
                                            "action": "suggest_ocr"})
                continue
            file_blocks = split_blocks(text, rel, is_pdf=True)
        else:
            text, reason = read_text(full)
            if text is None:
                summary["warnings"].append({"file": rel, "reason": reason})
                continue
            file_blocks = split_blocks(text, rel, is_pdf=False)
        blocks.extend(file_blocks)
        summary["sources"].append({"file": rel, "blocks": len(file_blocks),
                                   "chars": sum(b["char_len"] for b in file_blocks)})
        summary["blocks"] += len(file_blocks)

    # 确定性排序：按 locator 排序保证语料顺序稳定
    blocks.sort(key=lambda b: b["locator"])
    try:
        with open(corpus_path, "w", encoding="utf-8") as fh:
            for b in blocks:
                fh.write(json.dumps(b, ensure_ascii=False) + "\n")
    except OSError as exc:
        log("index write failed: " + str(exc))
        return 1
    write_json(os.path.join(args.work, "index_manifest.json"), summary)
    log("index ok: %d blocks, %d source(s), %d warning(s)"
        % (summary["blocks"], len(summary["sources"]), len(summary["warnings"])))
    return 0


def cmd_check(args) -> int:
    path = os.path.join(args.output, "result.json")
    obj, err = read_json(path)
    if obj is None:
        log("check failed: " + err)
        return 1
    if not obj.get("case_id"):
        log("check failed: missing case_id")
        return 1
    if not obj.get("status"):
        log("check failed: missing status")
        return 1
    log("check ok: status=%s" % obj.get("status"))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--output", default="/app/output")
    common.add_argument("--work", default="/app/work")
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Nanopub 断言抽取脚手架（仅标准库）")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("discover", parents=[common], help="扫描输入并写 input_manifest.json")
    sub.add_parser("skeleton", parents=[common], help="先落盘 result.json 骨架")
    sub.add_parser("index", parents=[common], help="切证据语料并写 evidence_corpus.jsonl")
    sub.add_parser("check", parents=[common], help="轻量结构门禁")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "discover":
        return cmd_discover(args)
    if args.cmd == "skeleton":
        return cmd_skeleton(args)
    if args.cmd == "index":
        return cmd_index(args)
    if args.cmd == "check":
        return cmd_check(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
