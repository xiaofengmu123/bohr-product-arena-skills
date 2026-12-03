#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 学术论文写作 Skill 的共享实现（纯标准库）。

设计目标：确定性（determinism）与可复核（verifiability）。

* 所有持久化 JSON 统一 canonical_json()：sort_keys=True、ensure_ascii=False、
  固定缩进，因此同一输入下两次运行得到逐字节一致的产物。
* result.json 不使用墙钟时间；change_log 的 ts 是「逻辑时钟」，由固定纪元
  加 step 序号秒派生，保证重跑可复现。
* 脚本只负责：骨架落盘、结构化证据记录合并、证据溯源校验、一致性检查、
  报告合并与自检；不生成任何科研内容，不补造数值/引用。

本模块不解析 PDF/图片内容（标准库无对应解析器）；材料解析由运行时的 Agent
用 pdftotext/渲染/OCR 完成，并以 records.jsonl 的形式提交结构化证据。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone

SCHEMA_VERSION = "1.0.0"
EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)

# 每个步骤固定 seq，保证 change_log 顺序确定。
STEP_SEQ = {
    "init": 1,
    "record": 2,
    "evidence": 3,
    "check": 4,
    "merge": 5,
}

# 状态集合：与完成度一致、如实降级。
STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")

# output_contract 未声明时的默认字段；声明则以题面为准并原样回填键名。
DEFAULT_CONTRACT = {
    "deliverable": "可编辑主稿件（Markdown 章节稿）",
    "fact_source_map": "事实-来源映射（locator + 逐字 quote）",
    "version_limits": "版本边界、人工确认项、材料缺口与异常",
}

# 已知产物字段 → 由脚本确定性回填的产物描述。
KNOWN_ARTIFACT_FIELDS = {
    "deliverable": {"path": "manuscript.md", "format": "markdown"},
    "fact_source_map": {"path": "fact_source_map.json", "format": "json"},
    "version_limits": {"path": "version_limits.md", "format": "markdown"},
}

PENDING_MARKERS = {
    "待确认": "unconfirmed",
    "缺失": "missing",
    "冲突待确认": "conflict_unconfirmed",
    "无法解析": "unparsed",
    "待核": "to_verify",
}

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB，超限跳过并记录。

RE_SOURCE = re.compile(r"\[S:([A-Za-z0-9_\-.]*)\]")
RE_CITE = re.compile(r"\[C:([A-Za-z0-9_\-.]*)\]")
RE_NUMBER = re.compile(r"(?<!\w)-?\d[\d,]*(?:\.\d+)?(?:%|‰)?\s*(?:[a-zA-ZµμΩ°±×·/]+)?")

def _c(*patterns):
    """编译一组不区分大小写、多行的正则（供章节/声明检测复用）。"""
    return [re.compile(p, re.I | re.M) for p in patterns]


SECTIONS_REQUIRED = [
    {"key": "abstract", "label": "摘要/Abstract",
     "patterns": _c(r"^#+\s*(摘要|abstract)")},
    {"key": "introduction", "label": "引言/Introduction",
     "patterns": _c(r"^#+\s*(引言|背景|introduction|background)")},
    {"key": "methods", "label": "方法/Methods",
     "patterns": _c(r"^#+\s*(方法|材料与方法|methods?|materials?\s+and\s+methods)")},
    {"key": "results", "label": "结果/Results",
     "patterns": _c(r"^#+\s*(结果|results?)")},
    {"key": "discussion", "label": "讨论/Discussion",
     "patterns": _c(r"^#+\s*(讨论|discussion)")},
    {"key": "conclusion", "label": "结论/Conclusion",
     "patterns": _c(r"^#+\s*(结论|conclusion|总结)")},
    {"key": "references", "label": "参考文献/References",
     "patterns": _c(r"^#+\s*(参考文献|references?|bibliography)")},
]

DECLARATIONS_REQUIRED = [
    {"key": "funding", "label": "经费/资金", "patterns": _c(r"经费|资金|funding|grant")},
    {"key": "competing_interests", "label": "利益冲突",
     "patterns": _c(r"利益冲突|competing\s+interests?|conflict\s+of\s+interest")},
    {"key": "data_availability", "label": "数据可得性",
     "patterns": _c(r"数据可得|data\s+availability")},
    {"key": "author_contributions", "label": "作者贡献",
     "patterns": _c(r"作者贡献|author\s+contributions?")},
]


# ---------------------------------------------------------------- 基础工具

def canonical_json(obj):
    """确定性 JSON 序列化：稳定键序、无 BOM、固定缩进。"""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(canonical_json(obj) + "\n")


def load_json(path):
    """读取 JSON；返回 (obj, err)。容错 BOM/坏编码/坏 JSON。"""
    if not os.path.isfile(path):
        return None, "missing_file"
    try:
        raw = _read_bytes_robust(path)
        text = _decode_robust(raw)
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def read_text(path):
    if not os.path.isfile(path):
        return ""
    try:
        return _decode_robust(_read_bytes_robust(path))
    except Exception:  # noqa: BLE001
        return ""


def _read_bytes_robust(path):
    with open(path, "rb") as fh:
        return fh.read()


def _decode_robust(raw):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def logical_ts(seq):
    return (EPOCH + timedelta(seconds=seq)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sort_key_natural(text):
    """自然排序键：(类型, 值) 二元组，避免 str/int 跨类型比较报错。"""
    parts = re.split(r"(\d+)", text or "")
    key = []
    for p in parts:
        if p == "":
            continue
        if p.isdigit():
            key.append((0, int(p)))
        else:
            key.append((1, p.lower()))
    return key


def sort_by_id(items, id_field):
    return sorted(items, key=lambda x: _sort_key_natural(str(x.get(id_field, ""))))


def _relpath(p, base):
    try:
        return os.path.relpath(p, base).replace("\\", "/")
    except ValueError:
        return p.replace("\\", "/")


# ---------------------------------------------------------------- 输入发现

def discover_input(input_dir):
    """递归发现输入文件，返回排序后的清单（按相对路径，确定性）。"""
    files = []
    for root, _dirs, names in os.walk(input_dir):
        for name in names:
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            rel = _relpath(full, input_dir)
            files.append({"path": full, "rel": rel, "size_bytes": size})
    return sorted(files, key=lambda x: x["rel"])


def parse_case(input_dir):
    """读取 case.json，返回 (case_id, output_contract, raw_case, err)。"""
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        # 兼容 case.json 放在子目录的极端情况。
        for f in discover_input(input_dir):
            if os.path.basename(f["path"]).lower() == "case.json":
                case_path = f["path"]
                break
    raw, err = load_json(case_path)
    if err:
        return None, None, None, err
    if not isinstance(raw, dict):
        return None, None, raw, "case.json is not a JSON object"
    case_id = raw.get("id") or raw.get("case_id")
    if not case_id:
        base = os.path.basename(case_path)
        case_id = base.rsplit(".", 1)[0] if "." in base else base
    contract = raw.get("output_contract")
    if not isinstance(contract, dict) or not contract:
        contract = dict(DEFAULT_CONTRACT)
    return case_id, contract, raw, None


# ---------------------------------------------------------------- init

def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：落盘材料索引骨架、contract_meta、result.json（partial）。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    files = discover_input(input_dir)
    case_id, contract, raw_case, case_err = parse_case(input_dir)
    if not isinstance(contract, dict) or not contract:
        contract = dict(DEFAULT_CONTRACT)
    if not case_id:
        case_id = "unknown_case"

    manifest = []
    materials = []
    for f in files:
        rel = f["rel"]
        if rel.split("/")[-1].startswith("."):
            continue
        if f["size_bytes"] > MAX_FILE_BYTES:
            manifest.append({"path": rel, "size_bytes": f["size_bytes"],
                             "sha256": None, "skip": "oversize>2MB"})
            continue
        try:
            raw = _read_bytes_robust(f["path"])
        except OSError as exc:
            manifest.append({"path": rel, "size_bytes": f["size_bytes"],
                             "sha256": None, "skip": str(exc)})
            continue
        digest = sha256_bytes(raw)
        kind = _guess_kind(rel)
        manifest.append({"path": rel, "size_bytes": len(raw),
                         "sha256": digest, "kind": kind, "encoding": "binary"})
        if rel.lower() in ("case.json",) or os.path.basename(rel).lower() in ("case.json", "task.md"):
            continue
        materials.append({
            "file": rel,
            "kind": kind,
            "size_bytes": len(raw),
            "sha256": digest,
            "locator_base": rel,
            "parse_status": "pending_model" if kind in ("pdf", "image", "docx", "xlsx", "pptx") else "raw_text",
            "segments": 0,
            "note": "由 Agent 用 pdftotext/渲染/OCR 解析后，以 records.jsonl 提交结构化证据",
        })

    # 降级：输入为空。
    no_material = len(materials) == 0 and len(files) == 0
    status = "insufficient_evidence" if no_material else "partial"
    if case_err and os.path.isfile(os.path.join(input_dir, "case.json")):
        status = "input_error"

    contract_keys = list(contract.keys())
    index = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "input_manifest": manifest,
        "output_contract": contract,
        "materials": materials,
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "output_contract_keys": contract_keys,
        "output_contract_declared": contract,
    })

    result = {
        "case_id": case_id,
        "status": status,
        "schema_version": SCHEMA_VERSION,
        "sources": {"claims": [], "citations": []},
        "uncertainty": [],
        "pending_human": [],
        "change_log": [],
        "errors": [] if not case_err else [{"step": "init", "message": "case.json 解析失败", "detail": case_err}],
        "degradations": [],
        "runtime": {"clock": "logical", "note": "不含墙钟时间，保证重跑一致", "steps": 1},
    }
    for key in contract_keys:
        result[key] = None
    result["change_log"].append(_log_entry("init", "骨架落盘，status=" + status))
    if no_material:
        result["degradations"].append(
            {"step": "init", "message": "输入目录为空，无可解析材料", "status": status})
    write_json(os.path.join(output_dir, "result.json"), result)

    summary = {
        "case_id": case_id,
        "status": status,
        "output_contract_keys": contract_keys,
        "input_files": len(files),
        "materials": len(materials),
        "manifest": manifest,
        "materials_list": materials,
    }
    write_json(os.path.join(work_dir, "init_summary.json"),
               {"seq": STEP_SEQ["init"], "ts": logical_ts(STEP_SEQ["init"]),
                "step": "init", "summary": summary})
    return summary


def _guess_kind(rel):
    ext = os.path.splitext(rel)[1].lower().lstrip(".")
    table = {
        "pdf": "pdf", "png": "image", "jpg": "image", "jpeg": "image", "gif": "image",
        "svg": "image", "tif": "image", "tiff": "image", "docx": "docx", "doc": "docx",
        "xlsx": "xlsx", "xls": "xlsx", "pptx": "pptx", "ppt": "pptx", "csv": "csv",
        "tsv": "tsv", "md": "markdown", "txt": "text", "json": "json", "jsonl": "jsonl",
        "yaml": "yaml", "yml": "yaml", "bib": "bibtex", "tex": "latex", "html": "html",
    }
    return table.get(ext, "other")


def _log_entry(step, note):
    seq = STEP_SEQ.get(step, 0)
    return {"seq": seq, "step": step, "ts": logical_ts(seq), "note": note}


# ---------------------------------------------------------------- record

def load_records(work_dir):
    """读取 records.jsonl；坏行单独返回并继续处理其余行。"""
    path = os.path.join(work_dir, "records.jsonl")
    if not os.path.isfile(path):
        return [], ["records.jsonl 不存在"]
    records = []
    errors = []
    text = _decode_robust(_read_bytes_robust(path))
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            obj = json.loads(line)
        except Exception as exc:  # noqa: BLE001
            errors.append({"line": lineno, "error": str(exc)})
            continue
        if not isinstance(obj, dict):
            errors.append({"line": lineno, "error": "非 JSON 对象"})
            continue
        obj["_line"] = lineno
        records.append(obj)
    return records, errors


def _validate_record(obj):
    """校验单条记录，返回 (kind, error)。"""
    rtype = obj.get("type")
    if rtype == "claim":
        required = ("claim_id", "quote", "locator")
        for k in required:
            if not str(obj.get(k, "")).strip():
                return "claim", "claim 缺字段 " + k
        return "claim", None
    if rtype == "citation":
        if not str(obj.get("key", "")).strip():
            return "citation", "citation 缺 key"
        return "citation", None
    if rtype == "conflict":
        if not str(obj.get("id", "")).strip() or not str(obj.get("description", "")).strip():
            return "conflict", "conflict 缺 id/description"
        return "conflict", None
    if rtype == "gap":
        if not str(obj.get("id", "")).strip() or not str(obj.get("description", "")).strip():
            return "gap", "gap 缺 id/description"
        return "gap", None
    return "unknown", "未知 type: " + str(rtype)


def _clean_record(obj, rtype):
    out = {k: v for k, v in obj.items() if not k.startswith("_")}
    if rtype == "claim":
        out = {
            "claim_id": str(out.get("claim_id", "")).strip(),
            "text": str(out.get("text", "")),
            "quote": str(out.get("quote", "")),
            "locator": str(out.get("locator", "")),
            "source_file": str(out.get("source_file", "")),
            "kind": str(out.get("kind", "fact")),
            "supporting_refs": [str(r) for r in (out.get("supporting_refs") or [])],
        }
    elif rtype == "citation":
        out = {
            "key": str(out.get("key", "")).strip(),
            "authors": str(out.get("authors", "")),
            "year": out.get("year"),
            "title": str(out.get("title", "")),
            "venue": str(out.get("venue", "")),
            "volume": out.get("volume"),
            "issue": out.get("issue"),
            "pages": out.get("pages"),
            "doi": str(out.get("doi", "")),
            "locator": str(out.get("locator", "")),
            "quote": str(out.get("quote", "")),
        }
    elif rtype == "conflict":
        out = {
            "id": str(out.get("id", "")).strip(),
            "description": str(out.get("description", "")),
            "parties": out.get("parties") or [],
            "resolution": str(out.get("resolution", "")),
        }
    elif rtype == "gap":
        out = {
            "id": str(out.get("id", "")).strip(),
            "description": str(out.get("description", "")),
            "scope": str(out.get("scope", "")),
            "impact": str(out.get("impact", "")),
        }
    return out


def record(index_path, work_dir):
    """把 records.jsonl 合并进 material_index.json（首见即留、按 id 排序）。"""
    index, err = load_json(index_path)
    if err or not isinstance(index, dict):
        index = {"claims": [], "citations": [], "conflicts": [], "gaps": []}
    records, read_errors = load_records(work_dir)

    buckets = {"claim": [], "citation": [], "conflict": [], "gap": []}
    seen = {}
    validate_errors = []
    for obj in records:
        rtype, verr = _validate_record(obj)
        if verr:
            validate_errors.append({"line": obj.get("_line"), "error": verr})
            continue
        key = obj.get("claim_id") or obj.get("key") or obj.get("id")
        if key in seen:
            validate_errors.append({"line": obj.get("_line"),
                                    "error": "重复 id/key: %s，保留首见" % key})
            continue
        seen[key] = True
        buckets[rtype].append(_clean_record(obj, rtype))

    for rtype in ("claim", "citation"):
        existing = {c.get("claim_id") or c.get("key"): c for c in index.get(
            "claims" if rtype == "claim" else "citations", [])}
        for obj in buckets[rtype]:
            existing[obj.get("claim_id") or obj.get("key")] = obj
        field = "claims" if rtype == "claim" else "citations"
        index[field] = sort_by_id(list(existing.values()),
                                  "claim_id" if rtype == "claim" else "key")

    for rtype, field in (("conflict", "conflicts"), ("gap", "gaps")):
        existing = {c.get("id"): c for c in index.get(field, [])}
        for obj in buckets[rtype]:
            existing[obj["id"]] = obj
        index[field] = sort_by_id(list(existing.values()), "id")

    index["schema_version"] = SCHEMA_VERSION
    write_json(index_path, index)
    summary = {
        "added": {k: len(v) for k, v in buckets.items()},
        "read_errors": read_errors,
        "validate_errors": validate_errors,
        "totals": {
            "claims": len(index.get("claims", [])),
            "citations": len(index.get("citations", [])),
            "conflicts": len(index.get("conflicts", [])),
            "gaps": len(index.get("gaps", [])),
        },
    }
    write_json(os.path.join(work_dir, "record_summary.json"),
               {"seq": STEP_SEQ["record"], "ts": logical_ts(STEP_SEQ["record"]),
                "step": "record", "summary": summary})
    return summary


# ---------------------------------------------------------------- 标记抽取

def _iter_body_lines(text):
    return [ln for ln in text.splitlines() if ln.strip()]


def extract_markers(draft_text):
    lines = _iter_body_lines(draft_text)
    sources = []
    cites = []
    pending = {label: [] for label in PENDING_MARKERS}
    ref_defs = {}
    for i, ln in enumerate(lines, 1):
        for m in RE_SOURCE.finditer(ln):
            sources.append({"token": m.group(1), "line": i})
        for m in RE_CITE.finditer(ln):
            cites.append({"token": m.group(1), "line": i})
        for label in PENDING_MARKERS:
            if ("[%s]" % label) in ln:
                pending[label].append(i)
        # 文末 [C:key] 定义行
        stripped = ln.strip()
        if re.match(r"^\[C:[A-Za-z0-9_\-.]+\]\s", stripped):
            key = re.match(r"^\[C:([A-Za-z0-9_\-.]+)\]\s", stripped).group(1)
            ref_defs[key] = {"line": i, "entry": stripped}
    return {"sources": sources, "cites": cites, "pending": pending, "ref_defs": ref_defs}


def _section_flags(draft_text, specs):
    flags = {}
    for spec in specs:
        flags[spec["key"]] = False
        for pattern in spec["patterns"]:
            if pattern.search(draft_text):
                flags[spec["key"]] = True
                break
    return flags


def _figure_table_numbers(draft_text, label, patterns):
    found = set()
    for p in patterns:
        for m in re.finditer(p, draft_text):
            found.add(int(m.group(1)))
    return sorted(found)


def _missing_range(nums):
    if not nums:
        return []
    missing = []
    for n in range(1, max(nums) + 1):
        if n not in nums:
            missing.append(n)
    return missing


def _naked_number_candidates(lines):
    """轻量提示：含 ≥4 个数值却无任何 [S: 标记的段落。仅提示，不阻断。"""
    candidates = []
    para = []
    start = 0
    for i, ln in enumerate(lines, 1):
        if ln.strip():
            if not para:
                start = i
            para.append(ln)
        else:
            _flush_para(para, start, candidates)
            para = []
    _flush_para(para, start, candidates)
    return candidates


def _flush_para(para, start, candidates):
    if not para:
        return
    text = "\n".join(para)
    if "[S:" in text or "[S: ]" in text:
        return
    nums = RE_NUMBER.findall(text)
    if len(nums) >= 4:
        candidates.append({"lines": [start, start + len(para) - 1],
                           "numbers": len(nums), "hint": "疑似裸数字段落，建议挂 [S:] 溯源"})


# ---------------------------------------------------------------- evidence

def validate_evidence(draft_path, index_path, work_dir):
    draft_text = read_text(draft_path)
    index, err = load_json(index_path)
    if err:
        index = {"claims": [], "citations": [], "conflicts": [], "gaps": []}

    extracted = extract_markers(draft_text)
    claims = index.get("claims", [])
    citations = index.get("citations", [])
    claim_by_id = {c.get("claim_id"): c for c in claims}
    cite_by_key = {c.get("key"): c for c in citations}

    dangling_sources = []
    missing_trace = []
    dangling_citations = []
    undefined_citations = []
    used_claim_ids = set()
    used_cite_keys = set()

    for s in extracted["sources"]:
        token = s["token"]
        if token == "":
            dangling_sources.append({"line": s["line"], "token": "", "issue": "空 [S:]"})
            continue
        used_claim_ids.add(token)
        if token not in claim_by_id:
            dangling_sources.append({"line": s["line"], "token": token,
                                     "issue": "索引中不存在该 claim"})
        else:
            c = claim_by_id[token]
            if not str(c.get("locator", "")).strip() or not str(c.get("quote", "")).strip():
                missing_trace.append({"claim_id": token,
                                      "issue": "缺 locator 或逐字 quote"})

    for c in extracted["cites"]:
        token = c["token"]
        if token == "":
            dangling_citations.append({"line": c["line"], "token": "", "issue": "空 [C:]"})
            continue
        used_cite_keys.add(token)
        if token not in cite_by_key:
            undefined_citations.append({"line": c["line"], "token": token,
                                        "issue": "索引中不存在该引用"})
        elif token not in extracted["ref_defs"]:
            undefined_citations.append({"line": c["line"], "token": token,
                                        "issue": "文末参考文献区未定义 [C:key]"})

    defined_unused_claims = sorted(set(claim_by_id) - used_claim_ids)
    defined_unused_cites = sorted(set(cite_by_key) - used_cite_keys)

    naked = _naked_number_candidates(_iter_body_lines(draft_text))

    ok = (not dangling_sources and not missing_trace and not dangling_citations
          and not undefined_citations)
    report = {
        "ok": ok,
        "counts": {
            "claims_in_index": len(claims),
            "citations_in_index": len(citations),
            "source_markers": len(extracted["sources"]),
            "cite_markers": len(extracted["cites"]),
            "reference_defs": len(extracted["ref_defs"]),
        },
        "dangling_sources": dangling_sources,
        "missing_trace": missing_trace,
        "dangling_citations": dangling_citations,
        "undefined_citations": undefined_citations,
        "defined_unused_claims": defined_unused_claims,
        "defined_unused_cites": defined_unused_cites,
        "naked_number_candidates": naked,
        "pending_markers": {k: v for k, v in extracted["pending"].items() if v},
    }
    write_json(os.path.join(work_dir, "evidence_report.json"),
               {"seq": STEP_SEQ["evidence"], "ts": logical_ts(STEP_SEQ["evidence"]),
                "step": "evidence", "report": report})
    return report


# ---------------------------------------------------------------- check

def check_consistency(draft_path, index_path, work_dir, result_path=None):
    draft_text = read_text(draft_path)
    index, err = load_json(index_path)
    if err:
        index = {"claims": [], "citations": [], "conflicts": [], "gaps": []}
    extracted = extract_markers(draft_text)

    sections = _section_flags(draft_text, SECTIONS_REQUIRED)
    declarations = _section_flags(draft_text, DECLARATIONS_REQUIRED)
    missing_sections = [s["label"] for s in SECTIONS_REQUIRED if not sections[s["key"]]]
    missing_declarations = [d["label"] for d in DECLARATIONS_REQUIRED if not declarations[d["key"]]]

    fig_nums = _figure_table_numbers(
        draft_text, "figure",
        (r"(?i)\bfig(?:ure)?\.?\s*(\d+)", r"图\s*(\d+)", r"图\s*(\d+)"))
    tab_nums = _figure_table_numbers(
        draft_text, "table",
        (r"(?i)\btable\.?\s*(\d+)", r"表\s*(\d+)"))
    figure_gaps = _missing_range(fig_nums)
    table_gaps = _missing_range(tab_nums)

    result_valid = True
    result_error = None
    if result_path and os.path.isfile(result_path):
        _, rerr = load_json(result_path)
        if rerr:
            result_valid = False
            result_error = rerr

    pending_flat = []
    for label, lines in extracted["pending"].items():
        for ln in lines:
            pending_flat.append({"label": label, "line": ln,
                                 "code": PENDING_MARKERS.get(label, label)})

    conflicts = index.get("conflicts", [])
    gaps = index.get("gaps", [])

    ok = (result_valid and not missing_sections and not missing_declarations
          and not figure_gaps and not table_gaps and not conflicts and not gaps)
    report = {
        "ok": ok,
        "result_valid": result_valid,
        "result_error": result_error,
        "sections_present": {s["label"]: sections[s["key"]] for s in SECTIONS_REQUIRED},
        "missing_sections": missing_sections,
        "declarations_present": {d["label"]: declarations[d["key"]] for d in DECLARATIONS_REQUIRED},
        "missing_declarations": missing_declarations,
        "figures": {"present": fig_nums, "missing": figure_gaps},
        "tables": {"present": tab_nums, "missing": table_gaps},
        "conflicts": conflicts,
        "gaps": gaps,
        "pending_markers": pending_flat,
    }
    write_json(os.path.join(work_dir, "check_report.json"),
               {"seq": STEP_SEQ["check"], "ts": logical_ts(STEP_SEQ["check"]),
                "step": "check", "report": report})
    return report


# ---------------------------------------------------------------- merge

def _load_work_report(work_dir, name):
    obj, err = load_json(os.path.join(work_dir, name))
    if err or not isinstance(obj, dict):
        return None
    return obj.get("report")


def merge_reports(result_path, work_dir):
    """Step 4：合并 evidence/check 报告到 result.json，并回填契约字段。"""
    result, err = load_json(result_path)
    if err or not isinstance(result, dict):
        result = {"case_id": None, "status": "failed",
                  "errors": [{"step": "merge", "message": "result.json 不可读", "detail": err}]}
    output_dir = os.path.dirname(os.path.abspath(result_path))
    index, _ = load_json(os.path.join(work_dir, "material_index.json"))
    meta, _ = load_json(os.path.join(work_dir, "contract_meta.json"))
    if index is None:
        index = {"claims": [], "citations": [], "conflicts": [], "gaps": []}

    ev = _load_work_report(work_dir, "evidence_report.json")
    chk = _load_work_report(work_dir, "check_report.json")

    # 契约字段：原样回填全部键；已知产物字段给出真实产物路径。
    contract_keys = []
    if meta and isinstance(meta, dict):
        contract_keys = meta.get("output_contract_keys") or list((meta.get("output_contract_declared") or {}).keys())
    if not contract_keys:
        contract_keys = list(DEFAULT_CONTRACT.keys())
    for key in contract_keys:
        if key in KNOWN_ARTIFACT_FIELDS:
            artifact = KNOWN_ARTIFACT_FIELDS[key]
            # merge 总会写出 fact_source_map.json 与 version_limits.md，
            # 因此其 produced 标志确定；deliverable 由 Agent 写 manuscript.md。
            produced = (key != "deliverable") or os.path.isfile(
                os.path.join(output_dir, artifact["path"]))
            result[key] = {
                "path": os.path.join(output_dir, artifact["path"]),
                "format": artifact["format"],
                "produced": produced,
            }
        else:
            result.setdefault(key, None)

    # 回填 sources（确定性排序）。
    claims_out = []
    for c in index.get("claims", []):
        claims_out.append({
            "claim_id": c.get("claim_id"),
            "locator": c.get("locator"),
            "quote": c.get("quote"),
            "source_file": c.get("source_file"),
            "kind": c.get("kind"),
            "supporting_refs": c.get("supporting_refs") or [],
        })
    citations_out = []
    for c in index.get("citations", []):
        citations_out.append({
            "key": c.get("key"),
            "authors": c.get("authors"),
            "year": c.get("year"),
            "title": c.get("title"),
            "venue": c.get("venue"),
            "doi": c.get("doi"),
            "locator": c.get("locator"),
            "quote": c.get("quote"),
        })
    result["sources"] = {
        "claims": sort_by_id(claims_out, "claim_id"),
        "citations": sort_by_id(citations_out, "key"),
    }

    # 不确定性：证据缺口 + 冲突 + 待核标记。
    uncertainty = []
    if ev:
        for item in ev.get("dangling_sources", []) + ev.get("missing_trace", []) + \
                ev.get("dangling_citations", []) + ev.get("undefined_citations", []):
            uncertainty.append({"source": "evidence", "kind": item.get("issue"),
                                "detail": item})
    for c in index.get("conflicts", []):
        uncertainty.append({"source": "conflict", "kind": "source_conflict", "detail": c})
    for g in index.get("gaps", []):
        uncertainty.append({"source": "gap", "kind": "material_gap", "detail": g})
    if chk:
        for m in chk.get("missing_sections", []):
            uncertainty.append({"source": "check", "kind": "missing_section", "detail": m})
        for m in chk.get("missing_declarations", []):
            uncertainty.append({"source": "check", "kind": "missing_declaration", "detail": m})
        for m in chk.get("pending_markers", []):
            uncertainty.append({"source": "check", "kind": "pending_marker", "detail": m})
    result["uncertainty"] = uncertainty

    # 人工确认项。
    pending_human = []
    for c in index.get("conflicts", []):
        pending_human.append({"id": c.get("id"), "item": "冲突待确认",
                              "detail": c.get("description")})
    for g in index.get("gaps", []):
        pending_human.append({"id": g.get("id"), "item": "材料缺口",
                              "detail": g.get("description")})
    if chk:
        for m in chk.get("pending_markers", []):
            pending_human.append({"id": "p%d" % m.get("line"), "item": "正文待核标记",
                                  "detail": "[%s] @line %s" % (m.get("label"), m.get("line"))})
    result["pending_human"] = pending_human

    # 版本边界：确定性写出 version_limits.md（若模型未产出则生成最小版）。
    limits_path = os.path.join(output_dir, "version_limits.md")
    if not os.path.isfile(limits_path):
        _write_version_limits(limits_path, index, uncertainty, pending_human)
    result.setdefault("version_limits", None)

    # 事实-来源映射：确定性写出 fact_source_map.json。
    fs_path = os.path.join(output_dir, "fact_source_map.json")
    write_json(fs_path, result["sources"])

    # change_log：按固定 step 顺序重建（确定性）。
    log = []
    for step in ("init", "record", "evidence", "check", "merge"):
        summary_file = {"init": "init_summary.json", "record": "record_summary.json",
                        "evidence": "evidence_report.json",
                        "check": "check_report.json"}.get(step)
        if summary_file:
            obj, serr = load_json(os.path.join(work_dir, summary_file))
            if not serr and isinstance(obj, dict):
                log.append({"seq": obj.get("seq", STEP_SEQ.get(step, 0)),
                            "step": obj.get("step", step),
                            "ts": obj.get("ts", logical_ts(STEP_SEQ.get(step, 0))),
                            "note": "见 %s" % summary_file})
    log.append(_log_entry("merge", "合并 evidence/check 报告并回填 result.json"))
    result["change_log"] = sorted(log, key=lambda x: (x.get("seq", 0), x.get("step", "")))

    # 状态提升：无悬空、无缺 trace、无缺口、主产物已产出 → complete。
    manifest_ok = os.path.isfile(os.path.join(output_dir, "manuscript.md"))
    ev_ok = bool(ev) and bool(ev.get("ok"))
    chk_ok = bool(chk) and bool(chk.get("ok"))
    if result.get("status") in ("partial", "complete") and manifest_ok and ev_ok and chk_ok:
        result["status"] = "complete"
    elif result.get("status") not in ("insufficient_evidence", "input_error", "failed"):
        result["status"] = "partial"

    result["schema_version"] = SCHEMA_VERSION
    result["runtime"] = {
        "clock": "logical",
        "note": "不含墙钟时间，保证同输入重跑一致",
        "steps": len(result["change_log"]),
    }
    write_json(result_path, result)
    return {"status": result["status"],
            "uncertainty_count": len(uncertainty),
            "pending_human_count": len(pending_human),
            "change_log_entries": len(result["change_log"])}


def _write_version_limits(path, index, uncertainty, pending_human):
    lines = ["# 版本边界与人工确认项（自动生成）", "",
             "本文件记录材料边界、缺口与待确认项；未确认部分不写入正文结论。", ""]
    lines.append("## 材料清单")
    for m in index.get("materials", []):
        lines.append("- %s（%s, %d bytes, %s）" % (
            m.get("file"), m.get("kind"), m.get("size_bytes", 0), m.get("parse_status")))
    if not index.get("materials"):
        lines.append("- 无材料")
    lines += ["", "## 待人工确认"]
    if pending_human:
        for p in pending_human:
            lines.append("- [%s] %s：%s" % (p.get("item"), p.get("id"), p.get("detail")))
    else:
        lines.append("- 无")
    lines += ["", "## 不确定性"]
    if uncertainty:
        for u in uncertainty:
            lines.append("- %s：%s" % (u.get("kind"), json.dumps(u.get("detail"), ensure_ascii=False)))
    else:
        lines.append("- 无")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------- selfcheck

def selfcheck():
    """最小夹具全流程自检 + 确定性双跑校验。返回 {'ok': bool, ...}。"""
    import tempfile
    import shutil

    tmp = tempfile.mkdtemp(prefix="acadw_selftest_")
    try:
        input_dir = os.path.join(tmp, "input")
        output_dir = os.path.join(tmp, "output")
        work_dir = os.path.join(tmp, "work")
        mat_dir = os.path.join(input_dir, "materials")
        os.makedirs(mat_dir)
        os.makedirs(work_dir)
        os.makedirs(output_dir)
        with open(os.path.join(input_dir, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": "selftest-case", "output_contract": {
                "deliverable": "稿件", "fact_source_map": "映射", "version_limits": "边界"}}, fh)
        with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# 任务\n生成摘要与结果段。\n")
        with open(os.path.join(mat_dir, "note.md"), "w", encoding="utf-8") as fh:
            fh.write("样本量 n=120；均值 3.4±0.2 mmol/L。\n")

        # 模型生成的证据记录。
        records = [
            {"type": "claim", "claim_id": "S1", "text": "样本量为 120",
             "quote": "样本量 n=120", "locator": "materials/note.md#L1",
             "source_file": "materials/note.md", "kind": "numeric"},
            {"type": "claim", "claim_id": "S2", "text": "均值 3.4±0.2 mmol/L",
             "quote": "均值 3.4±0.2 mmol/L", "locator": "materials/note.md#L1",
             "source_file": "materials/note.md", "kind": "numeric"},
            {"type": "citation", "key": "C1", "authors": "Doe J", "year": 2020,
             "title": "Example", "venue": "J. Test", "doi": "unknown",
             "locator": "materials/note.md#L1", "quote": "引用示例"},
        ]
        with open(os.path.join(work_dir, "records.jsonl"), "w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")

        # 模型生成的稿件（含 [S:]/[C:] 与文末引用定义）。
        manuscript = (
            "# 摘要\n\n本研究共纳入 [S:S1] 名受试者，均值为 [S:S2]。[C:C1]\n\n"
            "# 引言\n\n背景说明。[C:C1]\n\n# 方法\n\n描述。\n\n"
            "# 结果\n\n结果。\n\n# 讨论\n\n讨论。\n\n# 结论\n\n结论。\n\n"
            "# 参考文献\n\n[C:C1] Doe J. Example. J. Test 2020. DOI: unknown\n\n"
            "# 声明\n\n经费：无。[缺失] 利益冲突：无。 数据可得性：材料已说明。[缺失] 作者贡献：均参与。[缺失]\n"
        )
        with open(os.path.join(output_dir, "manuscript.md"), "w", encoding="utf-8") as fh:
            fh.write(manuscript)

        def run_once():
            idx = os.path.join(work_dir, "material_index.json")
            res = os.path.join(output_dir, "result.json")
            bootstrap_result(input_dir, output_dir, work_dir)
            record(idx, work_dir)
            validate_evidence(os.path.join(output_dir, "manuscript.md"), idx, work_dir)
            check_consistency(os.path.join(output_dir, "manuscript.md"), idx, work_dir, res)
            merge_reports(res, work_dir)
            obj, err = load_json(res)
            with open(res, "rb") as fh:
                digest = hashlib.sha256(fh.read()).hexdigest()
            return obj, err, digest

        obj1, err1, d1 = run_once()
        obj2, err2, d2 = run_once()

        checks = []
        def ck(name, cond):
            checks.append({"name": name, "pass": bool(cond)})
            if not cond:
                return False
            return True

        ck("result.json 合法 JSON", err1 is None)
        ck("case_id 正确", obj1 and obj1.get("case_id") == "selftest-case")
        ck("status 提升为 complete", obj1 and obj1.get("status") == "complete")
        ck("契约键回填", obj1 and all(k in obj1 for k in ("deliverable", "fact_source_map", "version_limits")))
        ck("sources 含 2 条 claim 与 1 条 citation",
           obj1 and len(obj1.get("sources", {}).get("claims", [])) == 2
           and len(obj1.get("sources", {}).get("citations", [])) == 1)
        ck("change_log 含 merge", obj1 and any(e.get("step") == "merge" for e in obj1.get("change_log", [])))
        ck("确定性：两次运行 result.json 逐字节一致", d1 == d2)

        # 降级：空输入目录。
        empty_in = os.path.join(tmp, "empty_in")
        empty_out = os.path.join(tmp, "empty_out")
        empty_work = os.path.join(tmp, "empty_work")
        os.makedirs(empty_in)
        s = bootstrap_result(empty_in, empty_out, empty_work)
        eobj, eerr = load_json(os.path.join(empty_out, "result.json"))
        ck("空输入 → insufficient_evidence 且合法", s.get("status") == "insufficient_evidence"
           and eerr is None and eobj.get("status") == "insufficient_evidence")

        # 降级：坏 JSON。
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        bootstrap_result(bad_in, bad_out, bad_work)
        bobj, berr = load_json(os.path.join(bad_out, "result.json"))
        ck("坏 JSON → input_error 且 result.json 合法",
           berr is None and bobj.get("status") == "input_error")

        ok = all(c["pass"] for c in checks)
        return {"ok": ok, "checks": checks,
                "digest": d1, "deterministic": d1 == d2}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
