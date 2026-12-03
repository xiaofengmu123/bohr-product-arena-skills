#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 共享实现：事实可追溯学术写作 Skill（鲁棒性变体）。

只依赖 Python 标准库。本模块不生成科研内容，只负责：
  1) 容错读取输入（utf-8-sig / utf-8 / gb18030 / latin-1 多编码回退，BOM 处理）；
  2) 扫描输入目录，识别 case.json / task.md / materials/，超大文件截断并留痕；
  3) 原子写盘（临时文件 + os.replace），任何中途失败都不留下半截文件；
  4) 落盘 result.json 骨架、contract_meta.json、material_index.json；
  5) 校验 [S:claim_id] 与 [C:key] 证据链（locator + 逐字 quote）；
  6) 章节 / 图表编号 / 待核标记一致性检查；
  7) 合并证据与检查报告回 result.json；
  8) 最小夹具自检（selfcheck）。

设计契约（鲁棒性变体）：
  - 所有公开函数都不因坏输入抛异常，返回纯 dict，由调用方决定退出码；
  - 确定性：字段顺序固定、键排序稳定、无随机数，重复运行结果一致（除运行时间戳）；
  - bootstrap 幂等：重复执行 init 重置骨架，不追加重复 change_log；
  - 大小上限：单文件 2MB、文本读取 30 万字符、索引 quote 单条 8000 字符，超限显式标注。
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

MAX_FILE_BYTES = 2_000_000      # 单材料文件大小上限：2MB
MAX_TEXT_CHARS = 300_000        # 单文本文件读取后保留字符数
MAX_QUOTE_CHARS = 8_000         # 材料索引中单条 quote 保留字符数
MAX_DRAFT_CHARS = 2_000_000     # 稿件读取上限

DEFAULT_CONTRACT_FIELDS = ["deliverable", "fact_source_map", "version_limits"]
STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")

# 材料文件扩展名（大小写不敏感）：文本类在 Step 1 解析，二进制类由 pdf-text/render/ocr 等工具解析
TEXT_EXTS = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".bib", ".tex", ".rtf", ".log"}
OPAQUE_EXTS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt",
               ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".svg", ".gif", ".webp", ".zip", ".ipynb"}

S_MARK = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
C_MARK = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")
REF_HEADING = re.compile(r"^#{1,6}\s*(参考文献|References|Bibliography|REFERENCES)\b", re.MULTILINE)
PENDING_MARK = re.compile(r"\[待确认\]|\[缺失\]|\[冲突待确认\]|\[无法解析\]|\[待核\]|\[PENDING\]|\[MISSING\]|\[CONFLICT\]")

# 通用章节/声明字段（学科模板按 output_contract 覆盖；这里用于缺失检测）
SECTION_ALIASES = {
    "abstract": (r"摘要|Abstract|ABSTRACT"),
    "introduction": (r"引言|绪论|Introduction|INTRODUCTION"),
    "methods": (r"方法|材料与方法|实验方法|Methods?|METHODS"),
    "results": (r"结果|Results?|RESULTS"),
    "discussion": (r"讨论|Discussion|DISCUSSION"),
    "conclusion": (r"结论|结语|Conclusion|CONCLUSION"),
    "references": (r"参考文献|References|Bibliography|REFERENCES"),
}
DECLARATION_ALIASES = {
    "data_availability": (r"数据可得性|数据可用性|Data availability|Data Availability"),
    "conflict_of_interest": (r"利益冲突|Conflict of interest|Competing interests"),
    "author_contributions": (r"作者贡献|Author contributions|Authorship"),
    "funding": (r"基金|资助|Funding|Acknowledg"),
}
FIG_PAT = re.compile(r"(?:图|Fig\.?|Figure)\s*(\d+)")
TAB_PAT = re.compile(r"(?:表|Table)\s*(\d+)")


# --------------------------------------------------------------------------- #
# 基础容错 IO
# --------------------------------------------------------------------------- #
def _decode(data: bytes):
    """按 utf-8-sig -> utf-8 -> gb18030 -> latin-1 回退解码，返回 (text, encoding)。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace"), "utf-8-replace"


def read_text(path, max_chars=MAX_TEXT_CHARS):
    """容错读取文本文件。返回 dict，永不抛异常。"""
    out = {"path": str(path), "ok": False, "text": "", "encoding": None,
           "truncated": False, "size_bytes": None, "error": None}
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        out["error"] = "cannot stat: %s" % exc
        return out
    out["size_bytes"] = size
    try:
        with open(path, "rb") as fh:
            if size > MAX_FILE_BYTES:
                data = fh.read(MAX_FILE_BYTES)
                out["truncated"] = True
                out["error"] = "file exceeds %d bytes; only first %d bytes read" % (MAX_FILE_BYTES, MAX_FILE_BYTES)
            else:
                data = fh.read()
    except OSError as exc:
        out["error"] = "read failed: %s" % exc
        return out
    text, enc = _decode(data)
    out["encoding"] = enc
    if len(text) > max_chars:
        text = text[:max_chars]
        out["truncated"] = True
    out["text"] = text
    out["ok"] = True
    return out


def load_json(path):
    """容错读取 JSON。返回 {ok, data, error, truncated, path}，永不抛异常。"""
    res = read_text(path, max_chars=MAX_TEXT_CHARS)
    if not res["ok"]:
        return {"ok": False, "data": None, "error": res["error"],
                "truncated": res["truncated"], "path": str(path)}
    text = res["text"].lstrip("\ufeff \t\r\n")
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        return {"ok": False, "data": None, "error": "invalid JSON: %s" % exc,
                "truncated": res["truncated"], "path": str(path)}
    return {"ok": True, "data": data, "error": None,
            "truncated": res["truncated"], "path": str(path)}


def safe_write_json(path, obj):
    """原子写 JSON：先写临时文件再 os.replace，失败返回 (False, error)。"""
    directory = os.path.dirname(path) or "."
    tmp_path = None
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_path, path)
        return True, None
    except Exception as exc:  # noqa: BLE001 —— 写盘失败降级
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return False, "write failed: %s" % exc


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def _is_material(name):
    lower = name.lower()
    return lower in TEXT_EXTS or lower in OPAQUE_EXTS or lower.startswith("material") or lower.startswith("supplement")


def _describe_material(path, input_dir):
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    desc = {"path": str(path), "rel": os.path.relpath(path, input_dir), "name": name,
            "ext": ext, "size_bytes": None, "status": "ok", "note": ""}
    try:
        desc["size_bytes"] = os.path.getsize(path)
    except OSError as exc:
        desc["status"] = "unreadable"
        desc["note"] = "cannot stat: %s" % exc
        return desc
    if desc["size_bytes"] > MAX_FILE_BYTES:
        desc["status"] = "oversized"
        desc["note"] = "exceeds %d bytes; parse the first %d bytes only" % (MAX_FILE_BYTES, MAX_FILE_BYTES)
    elif ext in OPAQUE_EXTS:
        desc["status"] = "opaque"
        desc["note"] = "binary/opaque; parse at Step 1 with pdf-text/render/ocr/office tools"
    else:
        desc["status"] = "ok"
    return desc


def discover_input(input_dir):
    """扫描输入目录，返回 {exists, case_path, task_path, materials, errors, degradations}。"""
    out = {"input_dir": str(input_dir), "exists": False, "case_path": None,
           "task_path": None, "materials": [], "errors": [], "degradations": []}
    if not os.path.isdir(input_dir):
        out["errors"].append("input dir missing: %s" % input_dir)
        return out
    out["exists"] = True
    names = sorted(os.listdir(input_dir))

    for cand in ("case.json", "case.jsonl"):
        p = os.path.join(input_dir, cand)
        if os.path.isfile(p):
            out["case_path"] = p
            break
    p = os.path.join(input_dir, "task.md")
    if os.path.isfile(p):
        out["task_path"] = p

    candidates = []
    mat_root = os.path.join(input_dir, "materials")
    if os.path.isdir(mat_root):
        for root, _dirs, files in os.walk(mat_root):
            for fn in sorted(files):
                candidates.append(os.path.join(root, fn))
    for fn in names:
        p = os.path.join(input_dir, fn)
        if os.path.isfile(p) and fn not in ("case.json", "case.jsonl", "task.md") and _is_material(fn):
            candidates.append(p)

    seen = set()
    for p in candidates:
        rp = os.path.abspath(p)
        if rp in seen:
            continue
        seen.add(rp)
        desc = _describe_material(p, input_dir)
        out["materials"].append(desc)
        if desc["status"] in ("oversized", "unreadable"):
            out["degradations"].append({"path": desc["path"], "reason": desc["note"]})
    return out


# --------------------------------------------------------------------------- #
# init：前 3 分钟落盘骨架
# --------------------------------------------------------------------------- #
def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：生成 result.json 骨架 + contract_meta.json + material_index.json。

    返回 {ok, result_path, contract_path, index_path, status, errors, degradations}。
    任何输入状态下都产出合法 result.json，绝不因坏输入崩溃。
    """
    ts = _now()
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    disc = discover_input(input_dir)
    errors = list(disc["errors"])
    degradations = list(disc["degradations"])
    contract = {}
    case_id = None
    status = "partial"
    contract_source = None

    if disc["case_path"]:
        contract_source = disc["case_path"]
        r = load_json(disc["case_path"])
        if r["ok"] and isinstance(r["data"], dict):
            data = r["data"]
            case_id = data.get("id") or data.get("case_id")
            oc = data.get("output_contract")
            if isinstance(oc, dict):
                contract = dict(oc)
            elif oc is None:
                contract = {k: None for k in DEFAULT_CONTRACT_FIELDS}
            else:
                errors.append("output_contract is not a JSON object; falling back to defaults")
                contract = {k: None for k in DEFAULT_CONTRACT_FIELDS}
            if r["truncated"]:
                degradations.append({"path": disc["case_path"], "reason": "case.json truncated on read"})
        else:
            status = "input_error"
            errors.append("case.json unreadable: %s" % (r["error"] or "unknown"))
            contract = {k: None for k in DEFAULT_CONTRACT_FIELDS}
    elif disc["materials"]:
        # 有材料但缺 case.json：无法知道任务与契约，如实标注
        status = "input_error"
        errors.append("case.json missing but material files found; output_contract unknown")
        contract = {k: None for k in DEFAULT_CONTRACT_FIELDS}
    else:
        status = "insufficient_evidence"
        errors.append("empty input: no case.json and no material files")
        contract = {k: None for k in DEFAULT_CONTRACT_FIELDS}

    if not case_id:
        if disc["case_path"]:
            stem = os.path.splitext(os.path.basename(disc["case_path"]))[0]
            case_id = stem if stem not in ("case",) else "unknown"
        else:
            case_id = "unknown"

    # 结果骨架：case_id + output_contract 全字段（未知键不删不改名）+ 固定附加字段
    result = {"case_id": case_id}
    for key, value in contract.items():
        result[key] = value if value is not None else None
    for field in DEFAULT_CONTRACT_FIELDS:
        result.setdefault(field, None)
    result.update({
        "status": status,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": errors,
        "degradations": degradations,
        "change_log": [{"ts": ts, "step": "init", "note": "result skeleton bootstrapped; status=%s" % status}],
        "runtime": {
            "input_dir": str(input_dir),
            "output_dir": str(output_dir),
            "work_dir": str(work_dir),
            "contract_source": contract_source,
            "bootstrapped_at": ts,
        },
    })

    contract_meta = {
        "case_id": case_id,
        "output_contract": contract,
        "contract_fields": list(contract.keys()),
        "status": status,
        "input_summary": disc,
        "created_at": ts,
    }

    material_index = {
        "case_id": case_id,
        "schema": "https://example.invalid/material-index/v1",
        "input_summary": disc,
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "degradations": degradations,
        "updated_at": ts,
    }

    out = {
        "ok": True,
        "result_path": os.path.join(output_dir, "result.json"),
        "contract_path": os.path.join(work_dir, "contract_meta.json"),
        "index_path": os.path.join(work_dir, "material_index.json"),
        "status": status,
        "errors": errors,
        "degradations": degradations,
    }
    ok1, e1 = safe_write_json(out["result_path"], result)
    ok2, e2 = safe_write_json(out["contract_path"], contract_meta)
    ok3, e3 = safe_write_json(out["index_path"], material_index)
    out["write_ok"] = bool(ok1 and ok2 and ok3)
    if not out["write_ok"]:
        out["ok"] = False
        out["errors"].extend(x for x in (e1, e2, e3) if x)
    return out


# --------------------------------------------------------------------------- #
# 证据溯源校验
# --------------------------------------------------------------------------- #
def _split_references(text):
    """按最后一次出现的参考文献标题切分正文与文献区。返回 (body, refs)。"""
    matches = list(REF_HEADING.finditer(text))
    if not matches:
        return text, ""
    pos = matches[-1].start()
    return text[:pos], text[pos:]


def _index_claims(index):
    if not isinstance(index, dict):
        return {}
    claims = index.get("claims")
    if not isinstance(claims, list):
        return {}
    mapping = {}
    for c in claims:
        if isinstance(c, dict) and isinstance(c.get("id"), str):
            mapping[c["id"]] = c
    return mapping


def _index_citations(index):
    if not isinstance(index, dict):
        return {}
    cites = index.get("citations")
    if not isinstance(cites, list):
        return {}
    mapping = {}
    for c in cites:
        if isinstance(c, dict) and isinstance(c.get("key"), str):
            mapping[c["key"]] = c
    return mapping


def _bare_fact_hints(body):
    """启发式标注疑似裸数字（正文中有数字但未紧跟 [S:] 标记），仅作人工复核提示，不作硬失败。"""
    hints = []
    pattern = re.compile(r"(?<![\w\]])[-+]?\d+(?:\.\d+)?\s*(?:%|mm|cm|nm|μm|µm|g|mg|kg|s|min|h|mL|L|mol|M|U|IU|px|℃|°C|mmHg|kPa|Pa|N|Hz|kDa|Da|×|x)?(?![\w\[])")
    for m in pattern.finditer(body):
        line = body[:m.start()].count("\n") + 1
        snippet = body[max(0, m.start() - 40):m.end() + 20].replace("\n", " ")
        hints.append({"line": line, "value": m.group(0), "snippet": snippet})
        if len(hints) >= 50:
            break
    return hints


def validate_evidence(draft_path, index_path, work_dir):
    """校验稿件中的 [S:]/[C:] 标记与材料索引。返回 report dict，ok 表示无硬失败。"""
    report = {
        "ok": False, "draft": str(draft_path), "index": str(index_path),
        "s_used": [], "s_defined": [], "s_dangling": [],
        "c_used": [], "c_defined": [], "c_dangling": [], "c_unused": [],
        "claim_problems": [], "citation_problems": [], "bare_fact_hints": [],
        "errors": [], "summary": {},
    }
    draft = read_text(draft_path, max_chars=MAX_DRAFT_CHARS)
    if not draft["ok"]:
        report["errors"].append("draft unreadable: %s" % draft["error"])
        return report
    index = load_json(index_path)
    if not index["ok"]:
        report["errors"].append("index unreadable: %s" % index["error"])
        return report

    text = draft["text"]
    body, refs = _split_references(text)
    claim_map = _index_claims(index.get("data"))
    cite_map = _index_citations(index.get("data"))

    s_used = sorted(set(S_MARK.findall(body)))
    s_defined = sorted(claim_map.keys())
    s_dangling = sorted(set(s_used) - set(s_defined))
    c_used = sorted(set(C_MARK.findall(body)))
    c_defined = sorted(set(C_MARK.findall(refs)))
    c_dangling = sorted(set(c_used) - set(c_defined))
    c_unused = sorted(set(c_defined) - set(c_used))

    for cid in s_defined:
        claim = claim_map[cid]
        loc = claim.get("locator")
        quote = claim.get("quote")
        if not loc or not isinstance(loc, str) or not loc.strip():
            report["claim_problems"].append({"claim_id": cid, "problem": "missing locator"})
        if quote is None or not isinstance(quote, str) or not quote.strip():
            report["claim_problems"].append({"claim_id": cid, "problem": "missing verbatim quote"})
        elif quote == "[无法解析]" or quote.startswith("[无法解析]"):
            report["claim_problems"].append({"claim_id": cid, "problem": "unparseable quote (explicitly marked)"})
        if not isinstance(claim.get("source_file"), str) or not claim["source_file"].strip():
            report["claim_problems"].append({"claim_id": cid, "problem": "missing source_file"})

    # 交叉核对：文末定义的引用在索引中有条目则补齐可回溯性；索引中声明了引用但未定义则提示
    for key in c_defined:
        if key not in cite_map:
            report["citation_problems"].append({"key": key, "problem": "defined in draft but missing in material_index.citations"})
    for key in cite_map:
        if key not in c_defined:
            report["citation_problems"].append({"key": key, "problem": "indexed citation never defined in reference section"})

    report.update({
        "s_used": s_used, "s_defined": s_defined, "s_dangling": s_dangling,
        "c_used": c_used, "c_defined": c_defined, "c_dangling": c_dangling,
        "c_unused": c_unused,
        "bare_fact_hints": _bare_fact_hints(body),
        "summary": {
            "s_used": len(s_used), "s_defined": len(s_defined), "s_dangling": len(s_dangling),
            "c_used": len(c_used), "c_defined": len(c_defined), "c_dangling": len(c_dangling),
            "claim_problems": len(report["claim_problems"]),
            "citation_problems": len(report["citation_problems"]),
            "bare_fact_hints": len(report["bare_fact_hints"]),
            "draft_truncated": draft["truncated"], "index_truncated": index["truncated"],
        },
    })
    report["ok"] = not (s_dangling or c_dangling or report["claim_problems"] or report["errors"])
    report["claim_problems"] = report["claim_problems"][:200]
    report["citation_problems"] = report["citation_problems"][:200]

    safe_write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 一致性检查
# --------------------------------------------------------------------------- #
def _heading_text(line):
    return re.sub(r"^#{1,6}\s*", "", line).strip()


def _check_numbering(text, pattern):
    numbers = sorted({int(x) for x in pattern.findall(text)})
    gaps = []
    for i, n in enumerate(numbers, start=1):
        if n != i:
            gaps.append(n)
    return numbers, gaps


def check_consistency(draft_path, index_path, work_dir, result_path=None):
    """章节 / 图表编号 / 待核标记 / 声明字段一致性检查。返回 report dict。"""
    report = {
        "ok": False, "draft": str(draft_path),
        "sections_present": [], "sections_missing": [],
        "figure_numbers": [], "figure_gaps": [], "table_numbers": [], "table_gaps": [],
        "pending_markers": [], "declarations_present": [], "declarations_missing": [],
        "uncertainty_covered": False, "errors": [], "summary": {},
    }
    draft = read_text(draft_path, max_chars=MAX_DRAFT_CHARS)
    if not draft["ok"]:
        report["errors"].append("draft unreadable: %s" % draft["error"])
        return report
    text = draft["text"]
    headings = [_heading_text(line) for line in text.splitlines()
                if re.match(r"^#{1,6}\s+", line)]
    heading_blob = "\n".join(headings)

    for name, aliases in SECTION_ALIASES.items():
        if any(re.search(a, heading_blob) for a in aliases):
            report["sections_present"].append(name)
        else:
            report["sections_missing"].append(name)
    for name, aliases in DECLARATION_ALIASES.items():
        if any(re.search(a, text) for a in aliases):
            report["declarations_present"].append(name)
        else:
            report["declarations_missing"].append(name)

    report["figure_numbers"], report["figure_gaps"] = _check_numbering(text, FIG_PAT)
    report["table_numbers"], report["table_gaps"] = _check_numbering(text, TAB_PAT)

    for m in PENDING_MARK.finditer(text):
        line = text[:m.start()].count("\n") + 1
        report["pending_markers"].append({"marker": m.group(0), "line": line})
        if len(report["pending_markers"]) >= 200:
            break

    uncertainty = []
    if result_path:
        r = load_json(result_path)
        if r["ok"] and isinstance(r["data"], dict):
            uncertainty = r["data"].get("uncertainty") or []
    report["uncertainty_covered"] = bool(uncertainty)

    report["summary"] = {
        "sections_missing": len(report["sections_missing"]),
        "declarations_missing": len(report["declarations_missing"]),
        "figure_gaps": report["figure_gaps"],
        "table_gaps": report["table_gaps"],
        "pending_markers": len(report["pending_markers"]),
        "uncertainty_covered": report["uncertainty_covered"],
        "draft_truncated": draft["truncated"],
    }
    report["ok"] = (not report["figure_gaps"] and not report["table_gaps"]
                    and not report["errors"])

    safe_write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# merge：合并报告回 result.json
# --------------------------------------------------------------------------- #
def merge_reports(result_path, work_dir):
    """读取 evidence/check 报告，回填 sources/uncertainty/pending_human/errors/degradations 并推进状态。"""
    out = {"ok": False, "result_path": str(result_path), "status": None,
           "errors": [], "change_applied": []}
    r = load_json(result_path)
    if not r["ok"] or not isinstance(r["data"], dict):
        out["errors"].append("result unreadable: %s" % r["error"])
        return out
    result = r["data"]
    evidence = load_json(os.path.join(work_dir, "evidence_report.json"))
    check = load_json(os.path.join(work_dir, "check_report.json"))
    ev = evidence["data"] if evidence["ok"] and isinstance(evidence["data"], dict) else {}
    chk = check["data"] if check["ok"] and isinstance(check["data"], dict) else {}

    sources = list(result.get("sources") or [])
    if ev:
        for cid in ev.get("s_used", []):
            if any(s.get("claim_id") == cid for s in sources if isinstance(s, dict)):
                continue
            sources.append({"claim_id": cid, "locator": None, "quote": None, "status": "used_in_draft"})

    uncertainty = list(result.get("uncertainty") or [])
    for item in chk.get("pending_markers", []):
        entry = {"marker": item["marker"], "line": item.get("line"), "resolved": False}
        if entry not in uncertainty:
            uncertainty.append(entry)
    for item in ev.get("claim_problems", []):
        entry = {"kind": "claim_problem", **item}
        if entry not in uncertainty:
            uncertainty.append(entry)
    for item in ev.get("citation_problems", []):
        entry = {"kind": "citation_problem", **item}
        if entry not in uncertainty:
            uncertainty.append(entry)
    if ev.get("summary", {}).get("bare_fact_hints"):
        entry = {"kind": "bare_fact_hints", "count": ev["summary"]["bare_fact_hints"],
                 "note": "heuristic hints only; verify each before editing"}
        if entry not in uncertainty:
            uncertainty.append(entry)

    pending = list(result.get("pending_human") or [])
    for sec in chk.get("declarations_missing", []):
        entry = {"kind": "missing_declaration", "field": sec}
        if entry not in pending:
            pending.append(entry)
    for sec in chk.get("sections_missing", []):
        entry = {"kind": "missing_section", "section": sec}
        if entry not in pending:
            pending.append(entry)
    if not chk.get("uncertainty_covered") and uncertainty:
        entry = {"kind": "verify_uncertainty", "note": "pending markers detected; confirm all are listed in uncertainty"}
        if entry not in pending:
            pending.append(entry)

    errors = list(result.get("errors") or [])
    for item in ev.get("errors", []) + chk.get("errors", []):
        if item not in errors:
            errors.append(item)

    degradations = list(result.get("degradations") or [])

    result["sources"] = sources
    result["uncertainty"] = uncertainty
    result["pending_human"] = pending
    result["errors"] = errors
    result["degradations"] = degradations
    # 幂等：相同语义的 merge 不重复追加 change_log（重复运行结果一致，除时间戳）
    log = result.setdefault("change_log", [])
    merge_note = "merged evidence/check reports; sources=%d uncertainty=%d pending=%d" % (
        len(sources), len(uncertainty), len(pending))
    if isinstance(log, list) and not (log and isinstance(log[-1], dict)
                                      and log[-1].get("step") == "merge"
                                      and log[-1].get("note") == merge_note):
        log.append({"ts": _now(), "step": "merge", "note": merge_note})

    # 状态推进：deliverable 已产出 + 证据/检查通过 -> complete；
    # input_error / insufficient_evidence / failed 不自动升级。
    deliverable = result.get("deliverable")
    deliverable_ready = deliverable not in (None, "", [], {})
    manuscript_path = os.path.join(os.path.dirname(result_path), "manuscript.md")
    if os.path.isfile(manuscript_path):
        deliverable_ready = True
    old_status = result.get("status")
    if old_status in ("input_error", "insufficient_evidence", "failed"):
        new_status = old_status
    elif deliverable_ready and ev.get("ok") and chk.get("ok"):
        new_status = "complete"
    else:
        new_status = "partial"
    result["status"] = new_status
    out["status"] = new_status
    out["change_applied"].append({"from": old_status, "to": new_status})

    ok, err = safe_write_json(result_path, result)
    out["ok"] = ok
    if not ok:
        out["errors"].append(err)
    return out


# --------------------------------------------------------------------------- #
# 自检
# --------------------------------------------------------------------------- #
def selfcheck():
    """最小夹具全流程自检：空输入 / 坏 JSON / 正常输入三种场景。"""
    checks = []
    base = tempfile.mkdtemp(prefix="skill_selfcheck_")
    try:
        # 场景 1：空输入
        empty_in = os.path.join(base, "empty_in")
        empty_out = os.path.join(base, "empty_out")
        empty_work = os.path.join(base, "empty_work")
        os.makedirs(empty_in)
        r1 = bootstrap_result(empty_in, empty_out, empty_work)
        checks.append({"name": "empty_input_no_crash", "pass": bool(r1["ok"] and r1["status"] == "insufficient_evidence"),
                       "detail": r1["status"]})

        # 场景 2：坏 JSON
        bad_in = os.path.join(base, "bad_in")
        bad_out = os.path.join(base, "bad_out")
        bad_work = os.path.join(base, "bad_work")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{this is not valid json")
        r2 = bootstrap_result(bad_in, bad_out, bad_work)
        j2 = load_json(os.path.join(bad_out, "result.json"))
        checks.append({"name": "bad_json_input_error", "pass": bool(r2["ok"] and r2["status"] == "input_error" and j2["ok"]),
                       "detail": r2["status"]})

        # 场景 3：正常输入全流程
        good_in = os.path.join(base, "good_in")
        good_out = os.path.join(base, "good_out")
        good_work = os.path.join(base, "good_work")
        os.makedirs(os.path.join(good_in, "materials"))
        with open(os.path.join(good_in, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": "fixture-1", "output_contract": {"deliverable": None,
                     "fact_source_map": None, "version_limits": None}}, fh)
        with open(os.path.join(good_in, "materials", "paper.md"), "w", encoding="utf-8") as fh:
            fh.write("# Paper\nSubjects: n=42, mean age 33.5 years.\n")
        r3 = bootstrap_result(good_in, good_out, good_work)
        # 填充索引
        idx_path = r3["index_path"]
        idx = load_json(idx_path)
        idx["data"]["claims"].append({"id": "S1", "text": "n=42", "locator": "materials/paper.md#1",
                                      "quote": "Subjects: n=42, mean age 33.5 years.",
                                      "source_file": "materials/paper.md", "claim_type": "number", "status": "ok"})
        idx["data"]["citations"].append({"key": "smith2020", "authors": "Smith J", "year": "2020",
                                         "title": "Example", "journal": "J Test", "doi": None})
        safe_write_json(idx_path, idx["data"])
        draft = ("# 结果\n受试者 n=42，平均年龄 33.5 岁 [S:S1] [C:smith2020]。\n\n"
                 "# 参考文献\n[C:smith2020] Smith J. Example. J Test 2020.\n")
        draft_path = os.path.join(good_work, "manuscript.md")
        with open(draft_path, "w", encoding="utf-8") as fh:
            fh.write(draft)
        ev = validate_evidence(draft_path, idx_path, good_work)
        chk = check_consistency(draft_path, idx_path, good_work, result_path=r3["result_path"])
        # 补 deliverable 使 merge 可推进到 complete
        res = load_json(r3["result_path"])
        res["data"]["deliverable"] = "manuscript.md"
        safe_write_json(r3["result_path"], res["data"])
        mg = merge_reports(r3["result_path"], good_work)
        # 幂等：重复 merge 不追加重复 change_log
        merge_reports(r3["result_path"], good_work)
        final = load_json(r3["result_path"])
        merge_logs = [x for x in final["data"].get("change_log", [])
                      if isinstance(x, dict) and x.get("step") == "merge"]
        idempotent = len(merge_logs) == 1
        checks.append({"name": "normal_flow_complete", "pass": bool(ev["ok"] and chk["ok"] and mg["ok"]
                                                                    and final["data"]["status"] == "complete"),
                       "detail": final["data"]["status"]})
        checks.append({"name": "merge_idempotent", "pass": idempotent,
                       "detail": "merge change_log entries=%d" % len(merge_logs)})
    finally:
        import shutil
        shutil.rmtree(base, ignore_errors=True)

    ok = all(c["pass"] for c in checks)
    return {"ok": ok, "checks": checks, "stdlib_only": True}
