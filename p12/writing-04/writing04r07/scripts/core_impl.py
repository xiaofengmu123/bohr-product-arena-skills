#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 语境判别 Skill 的共享实现（纯 Python 标准库，无第三方依赖）。

职责划分：本模块只做「可确定性的机械工作」，不产生任何判断结论——
  1. 鲁棒的输入发现与读取（空目录 / 坏 JSON / 坏编码 / 缺参数 / 超大文件全部优雅降级，不崩溃）
  2. Word(.docx) 正文与高亮锚点抽取（zipfile + xml.etree，识别黄色高亮候选锚点）
  3. 候选编号的确定性发现与索引（显式候选清单为权威，正则扫描为兜底）
  4. 结果骨架落盘、证据溯源校验、一致性检查、报告合并、最小夹具自检

判断「应修改 / 应保留」由加载本 Skill 的 Agent 按 SKILL.md 的语境判别流程完成，
本模块只校验其输出的结构、覆盖与可回查性。运行位置：Skill 根目录 /skills/weekly-skill。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import zipfile
from xml.etree import ElementTree as ET

# --------------------------------------------------------------------------- #
# 常量与约定
# --------------------------------------------------------------------------- #
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

MAX_TEXT_BYTES = 2 * 1024 * 1024        # 单个文本文件 2MB，超限跳过并记录
MAX_JSON_BYTES = 4 * 1024 * 1024        # 单个 JSON 文件 4MB
MAX_DOCX_BYTES = 20 * 1024 * 1024       # 单个 docx 20MB
MAX_DISCOVER_FILES = 200                # 输入目录最多登记 200 个文件

VERDICT_REVISE = "应修改"
VERDICT_KEEP = "应保留"
VERDICTS = (VERDICT_REVISE, VERDICT_KEEP)
VERDICT_ALIASES = {
    "revise": VERDICT_REVISE, "modify": VERDICT_REVISE, "修改": VERDICT_REVISE,
    "应修改": VERDICT_REVISE, "change": VERDICT_REVISE, "edit": VERDICT_REVISE,
    "keep": VERDICT_KEEP, "retain": VERDICT_KEEP, "保留": VERDICT_KEEP,
    "应保留": VERDICT_KEEP, "preserve": VERDICT_KEEP, "no_change": VERDICT_KEEP,
}

STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")

# 候选编号：要求字母前缀（C01-3、P01-12 等），避免误匹配 2023-12 之类日期。
CANDIDATE_ID_RE = re.compile(r"\b([A-Za-z]{1,4}\d{1,3}-\d{1,4})\b")
CASE_PREFIX_RE = re.compile(r"\b((?:C0[1-9]|P0[1-9]))-\d+\b")

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# 默认输出契约字段（题目统一输出字段 + Skill 附加字段）。
# 若 /input/case.json 存在 output_contract，则在 bootstrap 时并入其全部键。
DEFAULT_CONTRACT_FIELDS = [
    "case_id", "result", "evidence", "status", "uncertainties",
    "sources", "uncertainty", "pending_human", "change_log",
    "errors", "degradations", "runtime",
]


# --------------------------------------------------------------------------- #
# 1. 鲁棒读写
# --------------------------------------------------------------------------- #
def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def read_text_safe(path: str, max_bytes: int = MAX_TEXT_BYTES) -> dict:
    """以 utf-8-sig -> utf-8 -> gb18030 -> latin-1 顺序尝试解码；超限/失败不抛异常。"""
    out = {"path": path, "text": None, "error": None, "skipped": False, "reason": None, "encoding": None}
    if not os.path.exists(path):
        out["error"] = "not_found"
        return out
    if os.path.isdir(path):
        out["error"] = "is_directory"
        return out
    try:
        size = os.path.getsize(path)
    except OSError as e:
        out["error"] = f"stat_failed({e})"
        return out
    if size > max_bytes:
        out["skipped"] = True
        out["reason"] = f"too_large({size}B>{max_bytes}B)"
        return out
    raw = None
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        out["error"] = f"read_failed({e})"
        return out
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            out["text"] = raw.decode(enc)
            out["encoding"] = enc
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if out["text"] is None:
        out["error"] = "decode_failed"
    return out


def load_json_safe(path: str, max_bytes: int = MAX_JSON_BYTES) -> dict:
    """读取 JSON：坏 JSON 返回 error 而不抛异常，调用方据 error 降级。"""
    r = read_text_safe(path, max_bytes)
    if r.get("error") or r.get("skipped"):
        return {"path": path, "data": None, "error": r.get("error"), "skipped": r.get("skipped", False),
                "reason": r.get("reason")}
    try:
        data = json.loads(r["text"])
    except json.JSONDecodeError as e:
        return {"path": path, "data": None, "error": f"bad_json({e.lineno}:{e.colno})", "skipped": False,
                "reason": None}
    return {"path": path, "data": data, "error": None, "skipped": False, "reason": None}


def write_json_safe(path: str, obj) -> dict:
    """写 JSON：先建目录，失败返回 error 而不崩溃。"""
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        return {"path": path, "error": None}
    except OSError as e:
        return {"path": path, "error": f"write_failed({e})"}


# --------------------------------------------------------------------------- #
# 2. 输入发现
# --------------------------------------------------------------------------- #
def classify_file(name: str) -> str:
    low = name.lower()
    if low.endswith(".docx"):
        return "docx"
    if low.endswith(".json"):
        return "json"
    if low.endswith((".md", ".txt", ".markdown")):
        return "text"
    return "other"


def discover_input(input_dir: str) -> dict:
    """扫描输入目录；不假设固定文件名。返回文件清单与可识别的关键文件。"""
    files = []
    if not os.path.isdir(input_dir):
        return {"error": "input_dir_missing", "files": files, "case_json": None, "task_md": None,
                "docx": [], "candidate_files": []}
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as e:
        return {"error": f"list_failed({e})", "files": files, "case_json": None, "task_md": None,
                "docx": [], "candidate_files": []}
    for name in names[:MAX_DISCOVER_FILES]:
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        try:
            size = os.path.getsize(p)
        except OSError:
            size = -1
        files.append({"name": name, "path": p, "size": size, "kind": classify_file(name)})

    case_json = None
    task_md = None
    docx = []
    candidate_files = []
    for f in files:
        low = f["name"].lower()
        if f["kind"] == "json" and low in ("case.json", "input.json", "case_input.json"):
            if case_json is None:
                case_json = f
        elif f["kind"] == "text" and low in ("task.md", "task.txt", "task-instruction.txt"):
            if task_md is None:
                task_md = f
        if f["kind"] == "docx":
            docx.append(f)
        if re.search(r"candidate|候选|anchor|锚点|list|清单", low, re.I):
            candidate_files.append(f)
    return {"error": None, "files": files, "case_json": case_json, "task_md": task_md,
            "docx": docx, "candidate_files": candidate_files}


# --------------------------------------------------------------------------- #
# 3. Word(.docx) 解析：正文 + 高亮锚点
# --------------------------------------------------------------------------- #
def extract_docx(path: str, max_bytes: int = MAX_DOCX_BYTES) -> dict:
    """解析 docx：返回段落正文与黄色高亮（候选锚点）。不依赖第三方库。"""
    base = {"path": path, "error": None, "paragraphs": [], "anchors": [], "reason": None}
    try:
        size = os.path.getsize(path)
    except OSError as e:
        base["error"] = f"stat_failed({e})"
        return base
    if size > max_bytes:
        base["error"] = "docx_too_large"
        base["reason"] = f"{size}B>{max_bytes}B"
        return base
    try:
        with zipfile.ZipFile(path) as z:
            if "word/document.xml" not in z.namelist():
                base["error"] = "no_document_xml"
                return base
            data = z.read("word/document.xml")
    except (zipfile.BadZipFile, OSError) as e:
        base["error"] = f"bad_docx({e})"
        return base
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        base["error"] = f"bad_xml({e})"
        return base

    w_p = "{%s}p" % W_NS
    w_r = "{%s}r" % W_NS
    w_t = "{%s}t" % W_NS
    w_rpr = "{%s}rPr" % W_NS
    w_hl = "{%s}highlight" % W_NS
    w_val = "{%s}val" % W_NS

    paragraphs = []
    anchors = []
    for pi, p in enumerate(root.iter(w_p)):
        runs = list(p.iter(w_r))
        para_text = ""
        buf = []
        anchor_span = None
        for r in runs:
            run_text = "".join((t.text or "") for t in r.iter(w_t))
            hl = None
            rpr = r.find(w_rpr)
            if rpr is not None:
                hl_el = rpr.find(w_hl)
                if hl_el is not None:
                    hl = hl_el.get(w_val)
            start = len(para_text)
            para_text += run_text
            if hl is not None and hl not in ("none", ""):
                if anchor_span is None:
                    anchor_span = {"start": start, "runs": []}
                anchor_span["runs"].append(run_text)
            else:
                if anchor_span is not None:
                    anchors.append({
                        "para": pi,
                        "text": "".join(anchor_span["runs"]),
                        "paragraph": para_text,
                    })
                    anchor_span = None
        if anchor_span is not None:
            anchors.append({"para": pi, "text": "".join(anchor_span["runs"]), "paragraph": para_text})
        if para_text.strip():
            paragraphs.append({"index": pi, "text": para_text})
    return {"path": path, "error": None, "paragraphs": paragraphs, "anchors": anchors, "reason": None}


# --------------------------------------------------------------------------- #
# 4. 候选编号发现
# --------------------------------------------------------------------------- #
def _candidate_id_like(v) -> bool:
    return isinstance(v, str) and bool(CANDIDATE_ID_RE.search(v))


def extract_candidates_from_value(value, _depth=0) -> list:
    """从 JSON 片段中抽取候选描述（显式候选清单）。返回 [{candidate_id, ...}]。"""
    out = []
    if _depth > 6:
        return out
    if isinstance(value, list):
        for item in value:
            out.extend(extract_candidates_from_value(item, _depth + 1))
    elif isinstance(value, dict):
        cid = None
        for k in ("candidate_id", "candidateId", "candidate", "id", "候选编号", "编号", "候选ID", "锚点ID"):
            if k in value and isinstance(value[k], str):
                cid = value[k]
                break
        if cid is not None and CANDIDATE_ID_RE.search(cid):
            rec = dict(value)
            rec["candidate_id"] = cid
            out.append(rec)
        else:
            for v in value.values():
                out.extend(extract_candidates_from_value(v, _depth + 1))
    return out


def iter_candidate_ids_in_text(text: str) -> list:
    """正则兜底：从任意文本中扫描候选编号（保持出现顺序，去重）。"""
    seen = []
    for m in CANDIDATE_ID_RE.finditer(text or ""):
        cid = m.group(1)
        if cid not in seen:
            seen.append(cid)
    return seen


def _find_candidate_key(obj):
    """定位显式候选清单所在的 key（candidates / 候选清单 等），返回其值或 None。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower().replace(" ", "").replace("_", "")
            if kl in ("candidates", "candidatelist", "candidatelists", "候选清单", "候选列表", "候选", "锚点清单"):
                return v
        for v in obj.values():
            r = _find_candidate_key(v)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_candidate_key(v)
            if r is not None:
                return r
    return None


# --------------------------------------------------------------------------- #
# 5. 材料索引与骨架
# --------------------------------------------------------------------------- #
def _norm_case_id(raw, cand_ids):
    """优先用候选编号前缀确定固定案例编号；否则回退到 case.json 的 id。"""
    if cand_ids:
        m = CASE_PREFIX_RE.search(" ".join(cand_ids))
        if m:
            return m.group(1)
    if raw:
        m = re.search(r"\b(C0[1-9]|P0[1-9])\b", str(raw))
        if m:
            return m.group(1)
        return str(raw).strip()
    return "unknown"


def build_material_index(input_dir: str, work_dir: str) -> dict:
    """Step 0/1 核心：发现输入、解析 docx、发现候选，落盘 material_index.json。

    返回 (index, degrade_records)。任何失败都记录到 degradations，不抛异常。
    """
    degrade = []
    disc = discover_input(input_dir)
    if disc.get("error"):
        degrade.append({"scope": "input", "kind": disc["error"], "note": "输入目录缺失或不可读"})

    case_data = None
    case_err = None
    if disc.get("case_json"):
        r = load_json_safe(disc["case_json"]["path"])
        case_data = r.get("data")
        if r.get("error"):
            case_err = r["error"]
            degrade.append({"scope": "case_json", "kind": r["error"], "note": "case.json 解析失败，按缺失处理"})

    task_text = ""
    if disc.get("task_md"):
        r = read_text_safe(disc["task_md"]["path"])
        task_text = r.get("text") or ""
        if r.get("error") or r.get("skipped"):
            degrade.append({"scope": "task_md", "kind": r.get("error") or r.get("reason"),
                            "note": "task.md 读取异常"})

    # 显式候选清单（权威）
    explicit_candidates = []
    if isinstance(case_data, dict):
        raw_cands = _find_candidate_key(case_data)
        if raw_cands is not None:
            explicit_candidates = extract_candidates_from_value(raw_cands)
        # output_contract
        oc = case_data.get("output_contract")
    else:
        oc = None

    # 正则兜底：从 task.md + case.json 文本扫描候选编号
    scan_ids = []
    scan_ids += iter_candidate_ids_in_text(task_text)
    if case_data is not None:
        scan_ids += iter_candidate_ids_in_text(json.dumps(case_data, ensure_ascii=False))

    # docx 解析：正文 + 高亮锚点
    docx_results = []
    docx_anchor_texts = []
    for f in disc.get("docx", []):
        d = extract_docx(f["path"])
        docx_results.append(d)
        if d.get("error"):
            degrade.append({"scope": "docx", "kind": d["error"], "file": f["name"],
                            "note": "Word 解析失败，该材料按 [无法解析] 处理"})
        else:
            for a in d["anchors"]:
                docx_anchor_texts.append(a)
        # 从 docx 正文再兜底扫描候选编号
        for p in d.get("paragraphs", []):
            scan_ids += iter_candidate_ids_in_text(p["text"])
        for a in d.get("anchors", []):
            scan_ids += iter_candidate_ids_in_text(a["text"])

    # 候选集合：显式清单优先，其次 docx 高亮，再次正则兜底
    explicit_ids = [c.get("candidate_id") for c in explicit_candidates if c.get("candidate_id")]
    unique_ids = []
    for cid in explicit_ids + scan_ids:
        if cid and cid not in unique_ids:
            unique_ids.append(cid)

    # 高亮锚点与候选编号对齐（启发式：按出现顺序，显式清单给出顺序时直接对齐）
    anchors_for_index = []
    for i, a in enumerate(docx_anchor_texts):
        rec = {"anchor_index": i, "para": a.get("para"), "quote": a.get("text"),
               "context": a.get("paragraph"), "candidate_id": None}
        # 若显式清单按顺序提供，尝试顺序对齐（无法确认时留 pending）
        if i < len(explicit_ids):
            rec["candidate_id"] = explicit_ids[i]
        anchors_for_index.append(rec)

    # 原始 case.json 的 id / case_id
    raw_case_id = None
    if isinstance(case_data, dict):
        raw_case_id = case_data.get("case_id") or case_data.get("id") or case_data.get("caseId")

    case_id = _norm_case_id(raw_case_id, unique_ids)

    index = {
        "case_id": case_id,
        "input_dir": input_dir,
        "files": disc.get("files", []),
        "case_json_error": case_err,
        "output_contract": oc,
        "candidate_ids": unique_ids,
        "explicit_candidates": explicit_candidates,
        "docx": docx_results,
        "anchors": anchors_for_index,
        "conflicts": [],
        "gaps": [],
        "degradations": degrade,
        "built_at": _now(),
    }

    # 落盘 material_index.json（写失败不崩溃，仅记录）
    w = write_json_safe(os.path.join(work_dir, "material_index.json"), index)
    if w.get("error"):
        index["_index_write_error"] = w["error"]
    return index


def contract_fields(oc) -> list:
    """合并 output_contract 与默认字段，去重保持顺序。"""
    fields = list(DEFAULT_CONTRACT_FIELDS)
    if isinstance(oc, dict):
        for k in oc.keys():
            if isinstance(k, str) and k not in fields:
                fields.append(k)
    elif isinstance(oc, list):
        for k in oc:
            if isinstance(k, str) and k not in fields:
                fields.append(k)
    return fields


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """Step 0 必做：前 3 分钟内落盘 result.json 骨架 + 材料索引。

    返回给 main.py 打印的摘要；任何失败都不崩溃。
    """
    for d in (output_dir, work_dir):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass

    index = build_material_index(input_dir, work_dir)
    fields = contract_fields(index.get("output_contract"))
    case_id = index.get("case_id", "unknown")

    empty_input = (not index.get("files")) or (not index.get("candidate_ids") and not index.get("anchors"))
    status = "insufficient_evidence" if empty_input else "partial"

    skeleton = {k: None for k in fields}
    skeleton["case_id"] = case_id
    skeleton["status"] = status
    skeleton["result"] = []
    skeleton["evidence"] = {"source_files": [f.get("name") for f in index.get("files", [])],
                            "candidate_map": {}}
    skeleton["uncertainties"] = []
    skeleton["uncertainty"] = []
    skeleton["pending_human"] = []
    skeleton["sources"] = [{"name": f.get("name"), "path": f.get("path")} for f in index.get("files", [])]
    skeleton["change_log"] = [{"ts": _now(), "step": "init", "note": "骨架落盘（status=%s）" % status}]
    skeleton["errors"] = []
    skeleton["degradations"] = index.get("degradations", [])
    skeleton["runtime"] = {"started_at": _now(), "input_dir": input_dir, "output_dir": output_dir,
                           "work_dir": work_dir}

    w = write_json_safe(os.path.join(output_dir, "result.json"), skeleton)
    return {
        "case_id": case_id,
        "status": status,
        "candidate_ids": index.get("candidate_ids", []),
        "anchor_count": len(index.get("anchors", [])),
        "contract_fields": fields,
        "degradations": index.get("degradations", []),
        "result_write_error": w.get("error"),
    }


# --------------------------------------------------------------------------- #
# 6. 证据校验与一致性检查
# --------------------------------------------------------------------------- #
def _norm_verdict(v):
    if isinstance(v, str):
        return VERDICT_ALIASES.get(v.strip().lower()) or VERDICT_ALIASES.get(v.strip())
    return None


def load_result_json(path: str):
    r = load_json_safe(path)
    if r.get("error"):
        return {"data": None, "error": r["error"], "skipped": r.get("skipped"), "reason": r.get("reason")}
    return {"data": r["data"], "error": None, "skipped": False, "reason": None}


def validate_evidence(draft_path: str, index_path: str, work_dir: str) -> dict:
    """Step 3：校验每条判断的 [候选编号 / 二选一结论 / 依据 locator+quote]。

    报告悬空候选、缺失字段、越界候选、非二元结论。
    """
    res = load_result_json(draft_path)
    idx_r = load_json_safe(index_path)
    index = idx_r.get("data") if idx_r.get("data") is not None else {}
    expected_ids = list(index.get("candidate_ids") or [])

    report = {"dangling_sources": [], "missing_fields": [], "out_of_scope": [],
              "non_binary": [], "missing_candidates": [], "ok": True, "checked_at": _now()}

    if res.get("error"):
        report["ok"] = False
        report["result_read_error"] = res["error"]
        _write_report(work_dir, "evidence_report.json", report)
        return report

    data = res["data"] or {}
    judgments = data.get("result") or []
    covered = []
    for j in judgments:
        if not isinstance(j, dict):
            report["missing_fields"].append({"item": j, "issue": "judgment_not_object"})
            continue
        cid = j.get("candidate_id")
        if not cid:
            report["missing_fields"].append({"item": j, "issue": "missing_candidate_id"})
            continue
        covered.append(cid)
        if expected_ids and cid not in expected_ids:
            report["out_of_scope"].append(cid)
        verdict = _norm_verdict(j.get("verdict"))
        if verdict is None:
            report["non_binary"].append({"candidate_id": cid, "got": j.get("verdict")})
        else:
            j.setdefault("verdict", verdict)
        for req in ("observed_features", "contextual_function", "handling_direction"):
            if not j.get(req):
                report["missing_fields"].append({"candidate_id": cid, "issue": "missing_%s" % req})
        ev = j.get("evidence")
        if isinstance(ev, dict):
            if not ev.get("quote") and not ev.get("locator"):
                report["missing_fields"].append({"candidate_id": cid, "issue": "evidence_no_quote_no_locator"})
            elif not ev.get("quote"):
                report["missing_fields"].append({"candidate_id": cid, "issue": "evidence_no_quote"})
        elif not ev:
            report["missing_fields"].append({"candidate_id": cid, "issue": "missing_evidence"})

    for cid in expected_ids:
        if cid not in covered:
            report["missing_candidates"].append(cid)

    if (report["dangling_sources"] or report["missing_fields"] or report["out_of_scope"]
            or report["non_binary"] or report["missing_candidates"] or report.get("result_read_error")):
        report["ok"] = False
    _write_report(work_dir, "evidence_report.json", report)
    return report


def check_consistency(draft_path: str, index_path: str, work_dir: str, result_path: str = None) -> dict:
    """Step 3：输出契约、候选覆盖率、二选一、越界、声明字段一致性的三查。"""
    report = {"contract_missing": [], "scope_violations": [], "protected_review": [],
              "status_honest": None, "ok": True, "checked_at": _now()}

    res = load_result_json(draft_path)
    if res.get("error"):
        report["ok"] = False
        report["result_read_error"] = res["error"]
        _write_report(work_dir, "check_report.json", report)
        return report

    data = res["data"] or {}
    idx_r = load_json_safe(index_path)
    index = idx_r.get("data") if idx_r.get("data") is not None else {}
    expected_ids = list(index.get("candidate_ids") or [])

    # 契约字段齐备（缺失给 null 视为缺失，需显式出现）
    for f in DEFAULT_CONTRACT_FIELDS:
        if f not in data:
            report["contract_missing"].append(f)

    judgments = data.get("result") or []
    judged_ids = [j.get("candidate_id") for j in judgments if isinstance(j, dict)]
    for cid in expected_ids:
        if cid not in judged_ids:
            report["scope_violations"].append({"candidate_id": cid, "issue": "coverage_missing"})
    for cid in judged_ids:
        if expected_ids and cid not in expected_ids:
            report["scope_violations"].append({"candidate_id": cid, "issue": "out_of_scope"})

    # 软警告：应修改项的处理方向若含“删除/削弱”等强动作，进入人工复核清单（不自动判错）
    STRONG = ("删除", "删去", "去掉", "移除", "削弱", "降级", "取消")
    for j in judgments:
        if not isinstance(j, dict):
            continue
        if _norm_verdict(j.get("verdict")) == VERDICT_REVISE:
            hd = str(j.get("handling_direction") or "")
            if any(s in hd for s in STRONG):
                report["protected_review"].append({
                    "candidate_id": j.get("candidate_id"),
                    "note": "应修改项含强动作措辞，需确认是否误伤承担定义/条件/方法顺序/证据边界的功能",
                })

    # 状态诚实性：有缺失/越界却标 complete 时提示
    status = data.get("status")
    if status == "complete" and (report["contract_missing"] or report["scope_violations"]):
        report["status_honest"] = "status=complete 但存在契约缺失或覆盖缺口，建议 partial"

    if report["contract_missing"] or report["scope_violations"] or report.get("result_read_error"):
        report["ok"] = False
    _write_report(work_dir, "check_report.json", report)
    return report


def merge_reports(result_path: str, work_dir: str) -> dict:
    """Step 4：把 evidence/check 报告合并回 result.json，诚实回填状态。"""
    res = load_result_json(result_path)
    if res.get("error"):
        return {"error": res["error"], "merged": False}
    data = res["data"] if isinstance(res["data"], dict) else {}

    ev = load_json_safe(os.path.join(work_dir, "evidence_report.json")).get("data") or {}
    chk = load_json_safe(os.path.join(work_dir, "check_report.json")).get("data") or {}

    idx_r = load_json_safe(os.path.join(work_dir, "material_index.json"))
    index = idx_r.get("data") if idx_r.get("data") is not None else {}
    expected_ids = list(index.get("candidate_ids") or [])

    # 回填 uncertainties（覆盖/越界/非二元/缺字段）。
    # 机器派生的条目先清掉再按当前报告重建，保证 merge 幂等（重复运行结果一致）。
    _MACHINE_KINDS = {"coverage", "non_binary_verdict", "missing_candidates", "missing_fields"}
    un = [u for u in (data.get("uncertainties") or [])
          if not (isinstance(u, dict) and u.get("kind") in _MACHINE_KINDS)]
    if chk.get("scope_violations"):
        un.append({"kind": "coverage", "items": chk["scope_violations"]})
    if ev.get("non_binary"):
        un.append({"kind": "non_binary_verdict", "items": ev["non_binary"]})
    if ev.get("missing_candidates"):
        un.append({"kind": "missing_candidates", "items": ev["missing_candidates"]})
    if ev.get("missing_fields"):
        un.append({"kind": "missing_fields", "items": ev["missing_fields"]})
    data["uncertainties"] = un
    data["uncertainty"] = un

    # 回填 sources
    srcs = list(data.get("sources") or [])
    if not srcs and index.get("files"):
        srcs = [{"name": f.get("name"), "path": f.get("path")} for f in index["files"]]
        data["sources"] = srcs

    # 状态诚实提升：仅当无悬空、无缺口、无契约缺失、无越界、deliverable 已产出时 complete
    judged_ids = [j.get("candidate_id") for j in (data.get("result") or []) if isinstance(j, dict)]
    all_covered = all(cid in judged_ids for cid in expected_ids) and \
                  (not expected_ids or len(judged_ids) == len(expected_ids))
    no_gaps = not (ev.get("missing_fields") or ev.get("non_binary") or chk.get("scope_violations")
                   or chk.get("contract_missing"))
    has_result = bool(data.get("result"))
    if all_covered and no_gaps and has_result:
        data["status"] = "complete"
    elif has_result:
        data["status"] = "partial"

    cl = list(data.get("change_log") or [])
    cl.append({"ts": _now(), "step": "merge", "note": "合并 evidence/check 报告，status=%s" % data["status"]})
    data["change_log"] = cl

    w = write_json_safe(result_path, data)
    return {"merged": True, "status": data.get("status"), "write_error": w.get("error")}


def _write_report(work_dir: str, name: str, report: dict):
    try:
        os.makedirs(work_dir, exist_ok=True)
        with open(os.path.join(work_dir, name), "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 7. 最小夹具自检
# --------------------------------------------------------------------------- #
def _make_minimal_docx(path: str, paras):
    """构造一个最小 docx（仅含 word/document.xml，供解析器自检）。paras=[(text, highlighted)]。"""
    body = ""
    for text, highlighted in paras:
        if highlighted:
            body += ('<w:p><w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr>'
                     '<w:t xml:space="preserve">%s</w:t></w:r></w:p>' % text)
        else:
            body += ('<w:p><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % text)
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (W_NS, body))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", document)


def selfcheck() -> dict:
    """在临时目录跑一遍完整流水线 + 三种异常情况；断言通过返回 ok=True。"""
    checks = []
    tmp = tempfile.mkdtemp(prefix="ctx_skill_selfcheck_")

    def _ok(name, cond, detail=""):
        checks.append({"name": name, "ok": bool(cond), "detail": detail})
        return bool(cond)

    try:
        # --- 正常夹具 ---
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp, exist_ok=True)
        write_json_safe(os.path.join(inp, "case.json"), {
            "case_id": "C01",
            "output_contract": {"result": None, "evidence": None},
            "candidates": [
                {"candidate_id": "C01-1", "anchor": "significantly improved"},
                {"candidate_id": "C01-2", "anchor": "may be associated with"},
            ],
        })
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("语境判别任务：对黄色高亮候选逐项判断应修改/应保留。")
        _make_minimal_docx(os.path.join(inp, "C01_case.docx"), [
            ("常规正文。", False),
            ("significantly improved", True),
            (" 是候选锚点。", False),
        ])

        summary = bootstrap_result(inp, out, work)
        _ok("bootstrap_writes_skeleton",
            os.path.exists(os.path.join(out, "result.json")) and summary.get("case_id") == "C01")
        _ok("bootstrap_finds_candidates", set(summary.get("candidate_ids", [])) >= {"C01-1", "C01-2"})

        # 补一条判断后跑 evidence/check/merge
        r = load_json_safe(os.path.join(out, "result.json"))["data"]
        r["result"] = [{
            "candidate_id": "C01-1", "verdict": "应修改",
            "observed_features": "程度强调",
            "contextual_function": "无信息包装",
            "handling_direction": "仅清理强调词，保留数据结论",
            "evidence": {"locator": "第1段", "quote": "significantly improved"},
        }, {
            "candidate_id": "C01-2", "verdict": "应保留",
            "observed_features": "比较/关联限定",
            "contextual_function": "因果限定，保护结论边界",
            "handling_direction": "保留限定语",
            "evidence": {"locator": "第1段", "quote": "may be associated with"},
        }]
        write_json_safe(os.path.join(out, "result.json"), r)

        ev = validate_evidence(os.path.join(out, "result.json"),
                               os.path.join(work, "material_index.json"), work)
        chk = check_consistency(os.path.join(out, "result.json"),
                                os.path.join(work, "material_index.json"), work)
        _ok("evidence_pass_on_complete", ev.get("ok") is True, str(ev))
        _ok("check_pass_on_complete", chk.get("ok") is True, str(chk))

        mg = merge_reports(os.path.join(out, "result.json"), work)
        merged = load_json_safe(os.path.join(out, "result.json"))["data"]
        _ok("merge_promotes_complete", merged.get("status") == "complete", str(mg))

        # --- 异常 1：空输入目录 ---
        inp_empty = os.path.join(tmp, "empty")
        out2 = os.path.join(tmp, "out_empty")
        work2 = os.path.join(tmp, "work_empty")
        os.makedirs(inp_empty, exist_ok=True)
        s2 = bootstrap_result(inp_empty, out2, work2)
        _ok("empty_input_insufficient", s2.get("status") == "insufficient_evidence", str(s2))

        # --- 异常 2：坏 JSON ---
        inp_bad = os.path.join(tmp, "badjson")
        out3 = os.path.join(tmp, "out_badjson")
        work3 = os.path.join(tmp, "work_badjson")
        os.makedirs(inp_bad, exist_ok=True)
        with open(os.path.join(inp_bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json !!!")
        s3 = bootstrap_result(inp_bad, out3, work3)
        _ok("badjson_no_crash", os.path.exists(os.path.join(out3, "result.json")), str(s3))

        # --- 异常 3：超大文件跳过 ---
        inp_big = os.path.join(tmp, "big")
        out4 = os.path.join(tmp, "out_big")
        work4 = os.path.join(tmp, "work_big")
        os.makedirs(inp_big, exist_ok=True)
        write_json_safe(os.path.join(inp_big, "case.json"), {"case_id": "C02"})
        with open(os.path.join(inp_big, "task.md"), "wb") as f:
            f.write(b"x" * (MAX_TEXT_BYTES + 100))
        s4 = bootstrap_result(inp_big, out4, work4)
        _ok("oversized_file_skipped", any(str(d.get("kind", "")).startswith("too_large")
                                          for d in s4.get("degradations", [])), str(s4.get("degradations")))

        ok_all = all(c["ok"] for c in checks)
        return {"ok": ok_all, "checks": checks}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
