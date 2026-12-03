#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication 中间表示与可复核 Skill 的运行时脚手架。

仅依赖 Python 标准库。子命令（默认路径 /input、/app/output、/app/work）：

  discover     扫描输入目录，识别 case.json、task.md 与全部材料，写 input_manifest.json
  skeleton     依据 case.json 的 output_contract 先落盘合法 result.json 骨架与 plan.json
  index        把材料切成带稳定 locator 的证据语料，写 evidence_corpus.jsonl
  figure-model 抽取图/表/公式的题注与位置，写 figure_model.json（中间表示）
  assemble     把 work/assertions、work/sources.json、work/answer.json 合并成最终 result.json
  validate     校验 result.json 的合法性、契约字段与证据 locator，打印问题清单
  report       由 result.json 生成可编辑报告 report.md
  run          discover→skeleton→index→figure-model→assemble→validate 一次性执行（无模型抽取的骨架版）

设计取舍：所有推理结果先落到 work/ 下的结构化中间产物，再经 assemble 确定性合并，
避免直接改 result.json 造成字段丢失；时间戳取输入文件最大 mtime，保证同输入重复运行逐字节一致。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

__version__ = "2.0.0"

MAX_FILE = 2 * 1024 * 1024
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib",
}
PDF_EXT = ".pdf"
EPOCH_TS = "1970-01-01T00:00:00Z"

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
RELATION_TYPES = {
    "asserts", "reports", "finds", "observes", "measures", "defines",
    "proposes", "hypothesizes", "compares", "causes", "increases",
    "decreases", "correlates", "predicts", "negates", "describes",
    "evaluates", "other",
}
SUPPORT_LEVELS = {"direct", "indirect", "unsupported", "not_reported"}
CONFIDENCE_LEVELS = {"high", "medium", "low"}
EVIDENCE_TYPES = {"direct", "indirect", "figure", "table", "formula",
                  "caption", "metadata", "none"}

CANONICAL_CONTRACT = {
    "assertions": {"type": "array", "description": "原子断言列表"},
    "evidence_map": {"type": "array", "description": "断言到证据的映射"},
    "answer_summary": {"type": "string", "description": "人类可读摘要"},
}

RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "runtime",
}

WORK_SOURCES = "sources.json"
WORK_ANSWER = "answer.json"
WORK_EVIDENCE_MAP = "evidence_map.json"


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def stable_ts(root):
    """确定性时间戳：取输入目录最大文件 mtime，无文件则回退 EPOCH。"""
    latest = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                try:
                    latest = max(latest, int(os.path.getmtime(full)))
                except OSError:
                    continue
    except OSError:
        pass
    if latest <= 0:
        return EPOCH_TS
    from datetime import datetime, timezone
    return datetime.fromtimestamp(latest, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 容错读取；返回 (text, encoding) 或 (None, reason)。"""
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


def read_json(path):
    text, reason = read_text(path)
    if text is None:
        return None, "read_failed:" + reason
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json:" + str(exc)


def write_json(path, obj):
    """UTF-8 序列化，缩进 2，确定性字段顺序（由 dict 插入顺序保证）。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def deep_find(obj, keys):
    """递归查找 dict/list 中首个键名（大小写不敏感）匹配的 (value, key)。"""
    lowered = {k.lower() for k in keys}
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key.lower() in lowered:
                return val, key
        for val in obj.values():
            found = deep_find(val, keys)
            if found[0] is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = deep_find(item, keys)
            if found[0] is not None:
                return found
    return None, None


def find_case_id(case):
    if not isinstance(case, dict):
        return None
    for key in ("case_id", "caseId", "caseid"):
        if isinstance(case.get(key), str) and case[key].strip():
            return case[key].strip()
    for val in case.values():
        if isinstance(val, dict):
            cid = find_case_id(val)
            if cid:
                return cid
    cid = case.get("id")
    if isinstance(cid, str) and cid.strip():
        return cid.strip()
    return None


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract"})
    return raw


def normalize_contract(raw):
    """把契约规范化为 {field: {type: ...}}，缺省回退 canonical。"""
    if not raw:
        return dict(CANONICAL_CONTRACT)
    fields = {}
    if isinstance(raw, dict):
        for key, val in raw.items():
            if isinstance(val, dict):
                fields[key] = val
            elif isinstance(val, str):
                fields[key] = {"type": val}
            else:
                fields[key] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[name] = item
    if not fields:
        fields = dict(CANONICAL_CONTRACT)
    return fields


def default_for(spec):
    spec = spec or {}
    typ = str(spec.get("type", "")).lower()
    if typ in ("array", "list") or "items" in spec:
        return []
    if typ in ("object", "dict", "map"):
        return {}
    if typ in ("number", "float", "integer", "int"):
        return None
    return None


def build_skeleton(case_id, contract, ts):
    result = {"case_id": case_id or "unknown", "status": "partial"}
    for key, spec in contract.items():
        if key in RESERVED_KEYS:
            continue
        result[key] = default_for(spec)
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["errors"] = []
    result["degradations"] = []
    result["runtime"] = {
        "budget_seconds": 900,
        "budget_model_requests": 64,
        "token_budget_per_response": 16384,
        "deterministic": True,
        "script_version": __version__,
    }
    result["change_log"] = [{
        "seq": 1, "ts": ts, "step": "skeleton",
        "action": "partial_skeleton_written",
        "note": "先落盘的合法骨架；分析完成后经 assemble 回填并改 status",
    }]
    return result


# --------------------------------------------------------------------------- #
# discover
# --------------------------------------------------------------------------- #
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
                size = os.path.getsize(full)
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
                continue
            if size > MAX_FILE:
                manifest["warnings"].append({"file": rel, "reason": "size_exceeded"})
                continue
            if low.endswith(PDF_EXT) or os.path.splitext(low)[1].lower() in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


def load_manifest(work):
    path = os.path.join(work, "input_manifest.json")
    obj, err = read_json(path)
    if obj is None:
        return {"root": None, "case_files": [], "task_files": [],
                "materials": [], "warnings": [{"reason": err}]}
    return obj


def cmd_discover(args):
    manifest = scan_input(args.input)
    os.makedirs(args.work, exist_ok=True)
    write_json(os.path.join(args.work, "input_manifest.json"), manifest)
    print("discover: %d case, %d task, %d materials, %d warnings"
          % (len(manifest["case_files"]), len(manifest["task_files"]),
             len(manifest["materials"]), len(manifest["warnings"])))
    return 0


# --------------------------------------------------------------------------- #
# skeleton + plan
# --------------------------------------------------------------------------- #
def load_case(input_dir):
    """从 /input 读取 case.json；不存在返回 (None, None)，存在但坏 JSON 返回错误。"""
    for fn in ("case.json", "case.JSON", "Case.json"):
        path = os.path.join(input_dir, fn)
        if os.path.isfile(path):
            obj, err = read_json(path)
            return obj, err
    return None, None


def build_plan(case_id, contract, manifest, input_dir, ts):
    materials = []
    for rel in manifest.get("materials", []):
        full = os.path.join(input_dir, rel)
        n_par = 0
        n_char = 0
        txt, _reason = read_text(full) if os.path.splitext(rel)[1].lower() != PDF_EXT else (None, "pdf")
        if txt:
            n_char = len(txt)
            n_par = len([p for p in re.split(r"\n\s*\n", txt) if p.strip()])
        materials.append({"rel": rel, "locator_base": rel,
                          "characters": n_char, "paragraphs": n_par})
    return {
        "case_id": case_id or "unknown",
        "generated_at": ts,
        "task_files": manifest.get("task_files", []),
        "materials": materials,
        "output_fields": [{"field": k, "type": v.get("type", "string")}
                          for k, v in contract.items() if k not in RESERVED_KEYS],
        "extraction_order": [
            "discover", "skeleton", "index", "figure-model",
            "assertion_batches", "sources", "assemble", "validate", "report"],
        "pending": [],
    }


def cmd_skeleton(args):
    case, case_err = load_case(args.input)
    contract = CANONICAL_CONTRACT
    case_id = None
    if case is not None:
        case_id = find_case_id(case)
        contract = normalize_contract(find_output_contract(case))
    manifest = load_manifest(args.work)
    ts = stable_ts(args.input)
    result = build_skeleton(case_id, contract, ts)
    if case_err:
        result["errors"].append({"field": "case.json", "reason": case_err})
        result["status"] = "input_error"
    if not manifest.get("materials"):
        result["status"] = "insufficient_evidence"
        result["pending_human"].append(
            {"reason": "no_materials", "note": "未发现可用材料文件"})
    os.makedirs(args.output, exist_ok=True)
    write_json(os.path.join(args.output, "result.json"), result)
    write_json(os.path.join(args.work, "plan.json"),
               build_plan(case_id, contract, manifest, args.input, ts))
    print("skeleton: status=%s contract_fields=%d" %
          (result["status"], len(contract)))
    return 0


# --------------------------------------------------------------------------- #
# index（证据语料，稳定 locator）
# --------------------------------------------------------------------------- #
def pdf_to_pages(pdf_path):
    """调用 pdftotext 输出分页文本；不可用则返回 None。"""
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, "-layout", pdf_path, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    text = proc.stdout.decode("utf-8", errors="replace")
    return text.split("\f")


def split_pages(text):
    """按换页符分页；无换页符则整篇作为第 1 页。"""
    pages = text.split("\f")
    if len(pages) == 1:
        return pages
    return [p for p in pages if p.strip() or p == pages[-1]]


def split_paragraphs(page_text):
    parts = re.split(r"\n\s*\n", page_text)
    out = []
    for part in parts:
        if part.strip():
            out.append(part.strip())
    return out


def cmd_index(args):
    manifest = load_manifest(args.work)
    corpus = []
    degradations = []
    for rel in manifest.get("materials", []):
        full = os.path.join(args.input, rel)
        ext = os.path.splitext(rel)[1].lower()
        if ext == PDF_EXT:
            pages = pdf_to_pages(full)
            if pages is None:
                degradations.append(
                    {"file": rel, "reason": "pdf_text_unavailable",
                     "note": "无 pdftotext 或无文本层，建议走 OCR 工具"})
                continue
            for pidx, page in enumerate(pages, 1):
                for qidx, par in enumerate(split_paragraphs(page), 1):
                    corpus.append({
                        "locator": "%s#p%d.par%d" % (rel, pidx, qidx),
                        "file": rel, "page": pidx, "paragraph": qidx,
                        "char_start": None, "char_end": None, "text": par})
            continue
        txt, reason = read_text(full)
        if txt is None:
            degradations.append({"file": rel, "reason": reason})
            continue
        for pidx, page in enumerate(split_pages(txt), 1):
            for qidx, par in enumerate(split_paragraphs(page), 1):
                corpus.append({
                    "locator": "%s#p%d.par%d" % (rel, pidx, qidx),
                    "file": rel, "page": pidx, "paragraph": qidx,
                    "char_start": None, "char_end": None, "text": par})
    os.makedirs(args.work, exist_ok=True)
    path = os.path.join(args.work, "evidence_corpus.jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        for entry in corpus:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    write_json(os.path.join(args.work, "index_degradations.json"),
               {"degradations": degradations})
    print("index: %d evidence entries, %d degradations"
          % (len(corpus), len(degradations)))
    return 0


# --------------------------------------------------------------------------- #
# figure-model（图/表/公式中间表示）
# --------------------------------------------------------------------------- #
CAPTION_RE = re.compile(
    r"(?im)^\s*(figure|fig\.?|table|scheme)\s*\d+[\.:：]?\s*(.*)$")
FORMULA_RE = re.compile(r"(?m)\$\$.*?\$\$", re.DOTALL)


def cmd_figure_model(args):
    manifest = load_manifest(args.work)
    corpus_path = os.path.join(args.work, "evidence_corpus.jsonl")
    corpus = []
    if os.path.isfile(corpus_path):
        for line in open(corpus_path, "r", encoding="utf-8"):
            line = line.strip()
            if line:
                try:
                    corpus.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    figures, tables, formulas = [], [], []
    seen = set()
    fid = tid = mid = 0
    for entry in corpus:
        text = entry.get("text", "")
        for line in text.splitlines():
            m = CAPTION_RE.match(line.strip())
            if m:
                kind = m.group(1).lower()
                tag = "f" if kind.startswith(("fig", "scheme")) else "t"
                key = (tag, m.group(2).strip()[:80])
                if key in seen:
                    continue
                seen.add(key)
                if tag == "f":
                    fid += 1
                    figures.append({"figure_id": "F%02d" % fid,
                                    "kind": "figure",
                                    "locator": entry["locator"],
                                    "page": entry["page"],
                                    "caption": m.group(2).strip(),
                                    "mentions": []})
                else:
                    tid += 1
                    tables.append({"table_id": "T%02d" % tid,
                                   "kind": "table",
                                   "locator": entry["locator"],
                                   "page": entry["page"],
                                   "caption": m.group(2).strip()})
        for fm in FORMULA_RE.findall(text):
            mid += 1
            formulas.append({"formula_id": "M%02d" % mid,
                             "kind": "formula",
                             "locator": entry["locator"],
                             "page": entry["page"],
                             "latex": fm.strip()[:200]})
    # 若 PDF 且 pdftoppm 可用，把含图/表的页渲染成 PNG，便于后续视觉复核
    rendered = []
    exe = shutil.which("pdftoppm")
    pages_needed = sorted({e["page"] for e in figures + tables
                           if e.get("page")})
    if exe and pages_needed:
        out_dir = os.path.join(args.work, "rendered")
        os.makedirs(out_dir, exist_ok=True)
        for rel in manifest.get("materials", []):
            if os.path.splitext(rel)[1].lower() != PDF_EXT:
                continue
            for p in pages_needed:
                out_base = os.path.join(
                    out_dir, os.path.splitext(os.path.basename(rel))[0] + "_p%d" % p)
                try:
                    subprocess.run(
                        [exe, "-f", str(p), "-l", str(p), "-png",
                         os.path.join(args.input, rel), out_base],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=180)
                    if os.path.isfile(out_base + "-%d.png" % p):
                        rendered.append(os.path.relpath(
                            out_base + "-%d.png" % p, args.work))
                except (OSError, subprocess.SubprocessError):
                    pass
    model = {"figures": figures, "tables": tables, "formulas": formulas,
             "rendered_images": rendered}
    write_json(os.path.join(args.work, "figure_model.json"), model)
    print("figure-model: %d figures, %d tables, %d formulas, %d rendered"
          % (len(figures), len(tables), len(formulas), len(rendered)))
    return 0


# --------------------------------------------------------------------------- #
# assemble（把中间产物确定性合并为 result.json）
# --------------------------------------------------------------------------- #
def parse_items(text, path):
    """把断言文件解析为列表：JSON 数组 / 单对象 / JSONL 行。"""
    text = text.strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        obj = None
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        return [obj]
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            items.append(item)
    return items


def load_work_json(work, name):
    path = os.path.join(work, name)
    obj, _err = read_json(path)
    return obj if isinstance(obj, dict) else {}


def load_work_list(work, name):
    path = os.path.join(work, name)
    obj, _err = read_json(path)
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict) and isinstance(obj.get("sources"), list):
        return obj["sources"]
    return []


def load_assertions(work):
    d = os.path.join(work, "assertions")
    out = []
    if not os.path.isdir(d):
        return out
    for fn in sorted(os.listdir(d)):
        if not (fn.endswith(".json") or fn.endswith(".jsonl")):
            continue
        text, _reason = read_text(os.path.join(d, fn))
        if text is None:
            continue
        out.extend(parse_items(text, fn))
    # 去重：按 assertion_id 保留首个
    seen = {}
    for item in out:
        aid = item.get("assertion_id")
        if not aid:
            continue
        seen.setdefault(str(aid), item)
    items = list(seen.values())
    items.sort(key=lambda x: str(x.get("assertion_id", "")))
    return items


def derive_evidence_map(assertions):
    out = []
    for a in assertions:
        ev = a.get("evidence") or {}
        out.append({
            "assertion_id": a.get("assertion_id"),
            "source_id": a.get("source"),
            "locator": ev.get("locator"),
            "quote": ev.get("quote"),
            "evidence_type": ev.get("evidence_type"),
        })
    return out


def compute_status(result, n_assertions, n_materials):
    if result.get("errors"):
        return "input_error"
    if n_assertions == 0 and n_materials == 0:
        return "insufficient_evidence"
    if n_assertions > 0 and not result.get("pending_human"):
        return "ok"
    return "partial"


def cmd_assemble(args):
    case, case_err = load_case(args.input)
    contract = CANONICAL_CONTRACT
    case_id = None
    if case is not None:
        case_id = find_case_id(case)
        contract = normalize_contract(find_output_contract(case))
    manifest = load_manifest(args.work)
    ts = stable_ts(args.input)

    # 基础骨架（保证契约字段完整）
    base_path = os.path.join(args.output, "result.json")
    existing, _err = read_json(base_path)
    if case is not None or existing is None:
        result = build_skeleton(case_id, contract, ts)
    else:
        result = existing if isinstance(existing, dict) else build_skeleton(
            case_id, contract, ts)
    result.setdefault("case_id", case_id or "unknown")
    result.setdefault("status", "partial")

    assertions = load_assertions(args.work)
    sources = load_work_list(args.work, WORK_SOURCES)
    answer = load_work_json(args.work, WORK_ANSWER)

    result["assertions"] = assertions
    result["evidence_map"] = derive_evidence_map(assertions)
    if os.path.isfile(os.path.join(args.work, WORK_EVIDENCE_MAP)):
        em, _e = read_json(os.path.join(args.work, WORK_EVIDENCE_MAP))
        if isinstance(em, list):
            result["evidence_map"] = em
        elif isinstance(em, dict) and isinstance(em.get("evidence_map"), list):
            result["evidence_map"] = em["evidence_map"]

    # 契约字段回填：answer.json 里以同名键覆盖
    for key, val in answer.items():
        if key in RESERVED_KEYS:
            continue
        result[key] = val

    result["sources"] = sources
    if isinstance(answer.get("uncertainty"), list):
        result["uncertainty"] = answer["uncertainty"]
    if isinstance(answer.get("pending_human"), list):
        result["pending_human"] = answer["pending_human"]
    if isinstance(answer.get("errors"), list):
        result["errors"] = answer["errors"]
    if isinstance(answer.get("degradations"), list):
        result["degradations"] = answer["degradations"]
    if isinstance(answer.get("answer_summary"), str):
        result["answer_summary"] = answer["answer_summary"]
    if answer.get("status") in ALLOWED_STATUS:
        result["status"] = answer["status"]
    else:
        result["status"] = compute_status(
            result, len(assertions), len(manifest.get("materials", [])))

    # 索引降级信息并入
    ideg_path = os.path.join(args.work, "index_degradations.json")
    ideg, _e = read_json(ideg_path)
    if isinstance(ideg, dict) and isinstance(ideg.get("degradations"), list):
        for item in ideg["degradations"]:
            if item not in result["degradations"]:
                result["degradations"].append(item)

    result["change_log"].append({
        "seq": len(result["change_log"]) + 1, "ts": ts, "step": "assemble",
        "action": "merged_intermediates",
        "note": "合并 %d 条断言、%d 条来源" % (len(assertions), len(sources)),
    })
    os.makedirs(args.output, exist_ok=True)
    write_json(base_path, result)
    print("assemble: status=%s assertions=%d sources=%d" %
          (result["status"], len(assertions), len(sources)))
    return 0


# --------------------------------------------------------------------------- #
# validate
# --------------------------------------------------------------------------- #
REQUIRED_ASSERTION_KEYS = {
    "assertion_id", "text", "subject", "predicate", "object",
    "scope", "evidence", "support_level", "confidence", "source",
}


def load_corpus_locators(work):
    path = os.path.join(work, "evidence_corpus.jsonl")
    locs = set()
    if not os.path.isfile(path):
        return locs, False
    ok = True
    for line in open(path, "r", encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            locs.add(json.loads(line)["locator"])
        except (json.JSONDecodeError, KeyError):
            ok = False
    return locs, ok


def cmd_validate(args):
    path = os.path.join(args.output, "result.json")
    result, err = read_json(path)
    issues, warnings = [], []
    if result is None:
        print("validate FAIL: result.json 无法解析 (%s)" % err)
        return 1
    if not isinstance(result, dict):
        print("validate FAIL: result.json 顶层不是对象")
        return 1
    if not isinstance(result.get("case_id"), str) or not result["case_id"]:
        issues.append("缺少非空 case_id")
    if result.get("status") not in ALLOWED_STATUS:
        issues.append("status 非法: %r" % result.get("status"))

    contract = CANONICAL_CONTRACT
    case, case_err = load_case(args.input)
    if case is not None:
        contract = normalize_contract(find_output_contract(case))
    for key in contract:
        if key in RESERVED_KEYS:
            continue
        if key not in result:
            issues.append("契约字段缺失: %s" % key)

    locs, corpus_ok = load_corpus_locators(args.work)
    if not corpus_ok:
        warnings.append("证据语料不完整或缺失，无法全量校验 locator")
    assertions = result.get("assertions") or []
    for a in assertions:
        if not isinstance(a, dict):
            issues.append("断言非对象")
            continue
        aid = a.get("assertion_id", "?")
        for k in REQUIRED_ASSERTION_KEYS:
            if k not in a:
                issues.append("断言 %s 缺字段 %s" % (aid, k))
        ev = a.get("evidence") or {}
        if not isinstance(ev.get("quote"), str) or not ev["quote"].strip():
            warnings.append("断言 %s 缺逐字 quote" % aid)
        if ev.get("locator") and locs and ev["locator"] not in locs:
            warnings.append("断言 %s locator 不在语料: %s" % (aid, ev["locator"]))
        rel = (a.get("predicate") or {}).get("relation_type")
        if rel and rel not in RELATION_TYPES:
            warnings.append("断言 %s relation_type 非受控词: %r" % (aid, rel))
        if a.get("support_level") and a["support_level"] not in SUPPORT_LEVELS:
            warnings.append("断言 %s support_level 非法: %r" % (aid, a["support_level"]))
        if a.get("confidence") and a["confidence"] not in CONFIDENCE_LEVELS:
            warnings.append("断言 %s confidence 非法: %r" % (aid, a["confidence"]))

    for w in warnings:
        print("  warn: %s" % w)
    if issues:
        for i in issues:
            print("  ERROR: %s" % i)
        print("validate FAIL: %d hard errors, %d warnings" % (len(issues), len(warnings)))
        return 1
    print("validate OK: %d assertions, %d warnings" % (len(assertions), len(warnings)))
    return 0


# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #
def cmd_report(args):
    path = os.path.join(args.output, "result.json")
    result, err = read_json(path)
    if result is None:
        print("report FAIL: %s" % err)
        return 1
    lines = []
    lines.append("# 可复核报告（自动生成）")
    lines.append("")
    lines.append("- case_id: `%s`" % result.get("case_id"))
    lines.append("- status: `%s`" % result.get("status"))
    lines.append("")
    summary = result.get("answer_summary") or result.get("summary")
    if summary:
        lines.append("## 结论摘要")
        lines.append("")
        lines.append(str(summary))
        lines.append("")
    assertions = result.get("assertions") or []
    lines.append("## 断言与证据（%d 条）" % len(assertions))
    lines.append("")
    for a in assertions:
        aid = a.get("assertion_id", "?")
        text = a.get("text", "")
        ev = a.get("evidence") or {}
        sl = a.get("support_level", "")
        lines.append("- **%s**（%s）%s" % (aid, sl, text))
        lines.append("  - 定位：`%s`；证据类型：`%s`" % (
            ev.get("locator", "?"), ev.get("evidence_type", "?")))
        quote = ev.get("quote", "")
        if quote:
            lines.append("  - 引文：> %s" % quote.replace("\n", " "))
    lines.append("")
    lines.append("## 来源（%d 条）" % len(result.get("sources") or []))
    lines.append("")
    for s in result.get("sources") or []:
        if isinstance(s, dict):
            lines.append("- `%s` %s" % (s.get("source_id", "?"), s.get("title", "")))
    lines.append("")
    lines.append("## 不确定性 / 待人工项")
    lines.append("")
    for u in result.get("uncertainty") or []:
        lines.append("- %s" % (u if isinstance(u, str) else json.dumps(u, ensure_ascii=False)))
    for p in result.get("pending_human") or []:
        lines.append("- [人工] %s" % (p if isinstance(p, str) else json.dumps(p, ensure_ascii=False)))
    if result.get("degradations"):
        lines.append("")
        lines.append("## 降级说明")
        lines.append("")
        for d in result["degradations"]:
            lines.append("- %s" % (d if isinstance(d, str) else json.dumps(d, ensure_ascii=False)))
    lines.append("")
    out = os.path.join(args.output, "report.md")
    os.makedirs(args.output, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("report: %s" % out)
    return 0


# --------------------------------------------------------------------------- #
# run / CLI
# --------------------------------------------------------------------------- #
def cmd_run(args):
    for name, func in (("discover", cmd_discover), ("skeleton", cmd_skeleton),
                       ("index", cmd_index), ("figure-model", cmd_figure_model),
                       ("assemble", cmd_assemble)):
        code = func(args)
        if code != 0:
            print("run: 子命令 %s 退出码 %d" % (name, code))
            return code
    return cmd_validate(args)
