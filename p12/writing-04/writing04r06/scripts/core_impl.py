#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 共享实现：Word 锚点解析、候选建模、校验、投影与自检（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。本模块不生成任何科研判断内容，
只做输入发现、锚点抽取、候选模型骨架、证据/一致性校验与投影收口。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}
VERDICTS = ("应修改", "应保留")
DEFAULT_CONTRACT = ["result", "evidence", "status", "uncertainties"]
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _read_json(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except (OSError, ValueError) as e:
        return None, str(e)


def read_json_safe(path: str):
    return _read_json(path)


def sha256_file(path: str):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def list_files(root: str):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            out.append(os.path.join(dirpath, fn))
    return sorted(out)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or "")).strip()


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def find_case_json(input_dir: str):
    direct = os.path.join(input_dir, "case.json")
    if os.path.isfile(direct):
        return direct
    for p in list_files(input_dir):
        base = os.path.basename(p).lower()
        if base in ("case.json", "input.json") or base.endswith(".case.json"):
            return p
    return None


def find_task_md(input_dir: str):
    direct = os.path.join(input_dir, "task.md")
    if os.path.isfile(direct):
        return direct
    for p in list_files(input_dir):
        if os.path.basename(p).lower() == "task.md":
            return p
    return None


def find_docx(input_dir: str):
    for p in list_files(input_dir):
        if p.lower().endswith(".docx") and os.path.getsize(p) <= MAX_FILE_BYTES:
            return p
    return None


def find_case_id(case):
    if not isinstance(case, dict):
        return None
    for key in ("id", "case_id", "caseId", "challenge_id"):
        v = case.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _case_id_from_filename(path: str):
    if not path:
        return "unknown"
    base = os.path.basename(path)
    for ext in (".json", ".case.json"):
        if base.endswith(ext):
            base = base[: -len(ext)]
    return base or "unknown"


def find_candidates(case):
    """在 case.json 中弹性定位候选清单，兼容列表/字典/字符串与常见嵌套键。"""
    if not isinstance(case, dict):
        return []
    keys = ("candidates", "candidate_list", "candidateList", "candidates_list",
            "items", "flagged", "flagged_items")
    for key in keys:
        v = case.get(key)
        if isinstance(v, list):
            return v
    for sub in ("input", "task", "case", "data", "payload"):
        sub_obj = case.get(sub)
        if isinstance(sub_obj, dict):
            for key in keys:
                v = sub_obj.get(key)
                if isinstance(v, list):
                    return v
    return []


def _candidate_text(c) -> str:
    """从候选条目中取可能的原文文本（用于 quote 匹配）。"""
    if isinstance(c, str):
        return c
    if isinstance(c, dict):
        for key in ("text", "quote", "content", "sentence", "span", "原文", "内容"):
            v = c.get(key)
            if isinstance(v, str) and v.strip():
                return v
    return ""


def _normalize_candidate(c, idx: int, case_id: str):
    if isinstance(c, str):
        cid = c.strip() or _generated_cid(case_id, idx)
        return {"candidate_id": cid, "meta": None, "provided_text": c}
    if isinstance(c, dict):
        cid = None
        for key in ("candidate_id", "candidateId", "id", "number", "no", "label"):
            v = c.get(key)
            if isinstance(v, (str, int)) and str(v).strip():
                cid = str(v).strip()
                break
        if cid is None:
            cid = _generated_cid(case_id, idx)
        meta = {k: v for k, v in c.items()
                if k not in ("candidate_id", "candidateId", "id", "number", "no", "label")}
        return {"candidate_id": cid, "meta": meta, "provided_text": _candidate_text(c)}
    return {"candidate_id": _generated_cid(case_id, idx), "meta": None,
            "provided_text": ""}


def _generated_cid(case_id: str, idx: int) -> str:
    base = (case_id or "CAND").strip()
    return f"{base}-{idx + 1}"


# --------------------------------------------------------------------------- #
# Word (.docx) 解析：段落 + 黄色高亮区间（纯 zipfile + ElementTree）
# --------------------------------------------------------------------------- #
def _highlight_color(rPr):
    if rPr is None:
        return None
    hl = rPr.find("w:highlight", NS)
    if hl is None:
        return None
    val = hl.get("{%s}val" % W_NS)
    return (val or "yellow").lower()  # OOXML 缺省 w:val 时为黄色


def _paragraph_text(p):
    text_parts = []
    spans = []
    pos = 0
    p_hl = None
    pPr = p.find("w:pPr", NS)
    if pPr is not None:
        p_hl = _highlight_color(pPr.find("w:rPr", NS))
    for r in p.findall(".//w:r", NS):
        color = _highlight_color(r.find("w:rPr", NS)) or p_hl
        run_text = ""
        for t in r.findall("w:t", NS):
            run_text += t.text or ""
        for tab in r.findall("w:tab", NS):
            run_text += "\t"
        for br in r.findall("w:br", NS):
            run_text += "\n"
        if not run_text:
            continue
        start = pos
        pos += len(run_text)
        text_parts.append(run_text)
        if color:
            spans.append({"start": start, "end": pos, "color": color})
    return "".join(text_parts), spans


def parse_docx(path: str):
    """返回 (paragraphs, error)。paragraphs 每项含 index/text/highlights。"""
    try:
        with zipfile.ZipFile(path) as z:
            data = z.read("word/document.xml")
    except (OSError, KeyError, zipfile.BadZipFile) as e:
        return None, f"docx 打开/读取失败: {e}"
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        return None, f"document.xml 解析失败: {e}"
    body = root.find("w:body", NS)
    if body is None:
        return None, "document.xml 缺少 w:body"
    paragraphs = []
    for p in body.findall("w:p", NS):
        text, spans = _paragraph_text(p)
        if text.strip():
            paragraphs.append({"index": len(paragraphs), "text": text, "highlights": spans})
    if not paragraphs:
        return None, "docx 未提取到正文段落"
    return paragraphs, None


def _flatten_anchors(paragraphs):
    anchors = []
    for p in paragraphs:
        for sp in p["highlights"]:
            quote = p["text"][sp["start"]:sp["end"]]
            anchors.append({
                "paragraph_index": p["index"],
                "quote": quote,
                "start": sp["start"],
                "end": sp["end"],
                "color": sp["color"],
            })
    return anchors


def _split_sentences(text: str):
    parts = re.split(r"(?<=[。！？!?；;])", text or "")
    return [p for p in parts if p.strip()]


def _locate_sentence(text: str, start: int, end: int):
    bounds = []
    s_start = 0
    for m in re.finditer(r"[。！？!?；;]", text):
        bounds.append((s_start, m.end()))
        s_start = m.end()
    if s_start < len(text):
        bounds.append((s_start, len(text)))
    if not bounds:
        bounds = [(0, len(text))]
    hit = 0
    for i, (a, b) in enumerate(bounds):
        if a <= start < b or (start <= a and end > a):
            hit = i
            break
    return hit, bounds


def _build_context(paragraphs, anchor):
    p = paragraphs[anchor["paragraph_index"]]
    ptext = p["text"]
    si, bounds = _locate_sentence(ptext, anchor["start"], anchor["end"])
    def slice_bounds(idx):
        if 0 <= idx < len(bounds):
            return ptext[bounds[idx][0]:bounds[idx][1]].strip()
        return ""
    ctx = {
        "paragraph_text": ptext,
        "anchor_sentence": slice_bounds(si),
        "sentence_before": slice_bounds(si - 1),
        "sentence_after": slice_bounds(si + 1),
    }
    pidx = anchor["paragraph_index"]
    if pidx > 0:
        prev = paragraphs[pidx - 1]["text"]
        ctx["paragraph_before"] = prev[-600:]
    if pidx + 1 < len(paragraphs):
        nxt = paragraphs[pidx + 1]["text"]
        ctx["paragraph_after"] = nxt[:600]
    return ctx


# --------------------------------------------------------------------------- #
# 候选对齐：逐字 quote 匹配优先，文档顺序兜底
# --------------------------------------------------------------------------- #
def align_candidates(candidates, anchors):
    used = set()
    rows = []
    for c in candidates:
        q = _norm(c.get("provided_text") or "")
        anchor = None
        mode = None
        if q:
            for i, a in enumerate(anchors):
                if i in used:
                    continue
                if q == _norm(a["quote"]) or q in _norm(a["quote"]) or _norm(a["quote"]) in q:
                    anchor = a
                    used.add(i)
                    mode = "text"
                    break
        rows.append({"candidate": c, "anchor": anchor, "mode": mode, "anchor_idx": None})
    free = [i for i in range(len(anchors)) if i not in used]
    fi = 0
    for r in rows:
        if r["anchor"] is None and fi < len(free):
            r["anchor"] = anchors[free[fi]]
            r["anchor_idx"] = free[fi]
            r["mode"] = "order"
            fi += 1
    return rows, free


# --------------------------------------------------------------------------- #
# 骨架构造
# --------------------------------------------------------------------------- #
def _empty_result(case_id: str):
    return {
        "case_id": case_id,
        "result": [],
        "evidence": [],
        "status": "partial",
        "uncertainties": [],
        "uncertainty": [],  # 兼容别名，与 uncertainties 同内容
        "sources": [],
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": now_ts(), "ended_at": None},
        "artifacts": {},
    }


def _contract_fields(case):
    oc = case.get("output_contract")
    if isinstance(oc, dict):
        return list(oc.keys())
    if isinstance(oc, list):
        return [str(x) for x in oc if str(x).strip()]
    return list(DEFAULT_CONTRACT)


def _candidate_skeleton(c, anchor, mode, paragraphs):
    cid = c["candidate_id"]
    if anchor is None:
        return {
            "candidate_id": cid,
            "anchor": None,
            "context": None,
            "matched_by": mode,
            "provided_text": c.get("provided_text") or "",
            "formal_triggers": [],
            "observed_features": [],
            "contextual_function": None,
            "load_bearing": None,
            "protected_elements": [],
            "verdict": None,
            "rationale": None,
            "handling_direction": {"action": None, "preserve": []},
            "status": "unresolved",
        }
    return {
        "candidate_id": cid,
        "anchor": {
            "locator": f"第{anchor['paragraph_index'] + 1}段",
            "paragraph_index": anchor["paragraph_index"],
            "quote": anchor["quote"],
            "start": anchor["start"],
            "end": anchor["end"],
            "color": anchor["color"],
        },
        "context": _build_context(paragraphs, anchor),
        "matched_by": mode,
        "provided_text": c.get("provided_text") or "",
        "formal_triggers": [],
        "observed_features": [],
        "contextual_function": None,
        "load_bearing": None,
        "protected_elements": [],
        "verdict": None,
        "rationale": None,
        "handling_direction": {"action": None, "preserve": []},
        "status": "pending",
    }


def _harvest_notes(case):
    notes = {}
    if not isinstance(case, dict):
        return notes
    for key in ("description", "task", "instruction", "prompt", "notes", "context",
                "说明", "题目", "task_instruction", "genre", "体裁"):
        v = case.get(key)
        if isinstance(v, str) and v.strip():
            notes[key] = v.strip()
    return notes


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    change_log = []
    degradations = []
    errors = []

    case_path = find_case_json(input_dir)
    case, case_err = (read_json_safe(case_path) if case_path else (None, "未找到 case.json"))
    if case is None:
        cid = _case_id_from_filename(case_path) if case_path else "unknown"
        result = _empty_result(cid)
        result["status"] = "insufficient_evidence"
        result["errors"] = [case_err or "输入为空或缺少 case.json"]
        result["change_log"] = [{"ts": now_ts(), "step": "init", "note": "缺少输入，降级 insufficient_evidence"}]
        _write_json(os.path.join(output_dir, "result.json"), result)
        return result

    case_id = find_case_id(case) or _case_id_from_filename(case_path)
    result = _empty_result(case_id)
    for f in _contract_fields(case):
        if f not in result:
            result[f] = None

    # 材料发现
    docx_path = find_docx(input_dir)
    paragraphs, docx_err = (None, None)
    docx_meta = None
    if docx_path:
        paragraphs, docx_err = parse_docx(docx_path)
        if docx_err:
            errors.append(f"docx 解析失败: {docx_err}")
            degradations.append("docx_parse_failed")
        else:
            docx_meta = {"path": docx_path, "sha256": sha256_file(docx_path),
                         "paragraph_count": len(paragraphs)}
    else:
        degradations.append("no_docx_found")

    # 候选清单
    raw_candidates = find_candidates(case)
    candidates = [_normalize_candidate(c, i, case_id) for i, c in enumerate(raw_candidates)]
    anchors = _flatten_anchors(paragraphs) if paragraphs else []
    aligned, free = align_candidates(candidates, anchors)

    model_candidates = [_candidate_skeleton(r["candidate"], r["anchor"], r["mode"], paragraphs)
                        for r in aligned]
    unresolved = sum(1 for c in model_candidates if c.get("status") == "unresolved")

    # 候选清单缺失但存在高亮：以高亮区间补建候选（不凭文件名/体裁补造文本，quote 来自原文）
    if not raw_candidates and anchors and paragraphs:
        model_candidates = []
        for i, a in enumerate(anchors):
            c = _normalize_candidate(_generated_cid(case_id, i), i, case_id)
            model_candidates.append(_candidate_skeleton(c, a, "highlight", paragraphs))
        degradations.append("candidate_list_missing_used_highlights")

    # 若 docx 缺失/解析失败，候选仍保留骨架，锚点缺失
    if docx_err and raw_candidates:
        degradations.append("anchors_unresolved_docx_error")

    model = {
        "case_id": case_id,
        "source_docx": docx_meta,
        "candidate_count": len(model_candidates),
        "anchor_count": len(anchors),
        "unresolved_count": unresolved,
        "created_at": now_ts(),
        "candidates": model_candidates,
    }
    material = {
        "case_id": case_id,
        "docx": docx_meta,
        "paragraphs": paragraphs or [],
        "anchors": anchors,
        "error": docx_err,
    }
    plan = {
        "case_id": case_id,
        "genre_hint": _harvest_notes(case),
        "candidate_count": len(model_candidates),
        "anchor_count": len(anchors),
        "contract_fields": _contract_fields(case),
        "judgment_schema": {
            "verdict_values": list(VERDICTS),
            "steps": ["定位", "识别形式", "确定语境功能", "负载测试", "边界与方向"],
        },
        "protected_functions": [
            "正式/操作性定义", "适用条件", "否定范围", "方法顺序与步骤编号",
            "证据限定", "结论边界", "章节功能",
        ],
        "created_at": now_ts(),
    }

    _write_json(os.path.join(work_dir, "material_extract.json"), material)
    _write_json(os.path.join(work_dir, "candidate_model.json"), model)
    _write_json(os.path.join(work_dir, "case_plan.json"), plan)

    result["result"] = []
    result["sources"] = _build_sources(model, result)
    result["uncertainties"] = []
    if docx_err:
        result["uncertainties"].append({"item": "docx", "note": docx_err})
    if unresolved:
        result["uncertainties"].append({"item": "anchors", "note": f"{unresolved} 个候选未定位锚点"})
    if not raw_candidates and anchors:
        result["uncertainties"].append({"item": "candidate_list", "note": "候选清单缺失，按高亮补建"})
    result["errors"] = errors
    result["degradations"] = degradations
    result["change_log"] = [{"ts": now_ts(), "step": "init",
                             "note": f"骨架落盘：{len(model_candidates)} 个候选，{len(anchors)} 个锚点"}]
    result["artifacts"] = {
        "candidate_model": "/app/work/candidate_model.json",
        "material_extract": "/app/work/material_extract.json",
        "case_plan": "/app/work/case_plan.json",
    }
    _write_json(os.path.join(output_dir, "result.json"), result)
    return result


# --------------------------------------------------------------------------- #
# 校验：候选模型完整性（Step 2）
# --------------------------------------------------------------------------- #
def validate_model(model_path: str, work_dir: str):
    model, err = read_json_safe(model_path)
    if model is None:
        report = {"ok": False, "checked": 0, "issues": [{"problem": "candidate_model 不可解析: " + str(err)}],
                  "ts": now_ts()}
        _write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report
    candidates = model.get("candidates", [])
    issues = []
    warnings = []
    for c in candidates:
        cid = c.get("candidate_id", "?")
        verdict = c.get("verdict")
        if verdict not in VERDICTS:
            issues.append({"candidate_id": cid, "problem": "verdict 缺失或非二选一（应修改/应保留）"})
        if not c.get("contextual_function"):
            issues.append({"candidate_id": cid, "problem": "contextual_function 缺失"})
        if not c.get("rationale"):
            issues.append({"candidate_id": cid, "problem": "rationale（可回查依据）缺失"})
        anchor = c.get("anchor") or {}
        if not anchor.get("quote"):
            issues.append({"candidate_id": cid, "problem": "anchor.quote 缺失，无可回查原文依据"})
        hd = c.get("handling_direction") or {}
        if not hd.get("action"):
            issues.append({"candidate_id": cid, "problem": "handling_direction.action 缺失"})
        if verdict == "应修改" and not hd.get("preserve"):
            warnings.append({"candidate_id": cid, "problem": "应修改项建议写明不可丢失信息 preserve"})
    report = {"ok": len(issues) == 0, "checked": len(candidates),
              "issues": issues, "warnings": warnings, "ts": now_ts()}
    _write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 一致性检查：覆盖 / 越界 / 二选一 / quote 回查（Step 2）
# --------------------------------------------------------------------------- #
def _coverage_issues(result, model):
    """覆盖 / 越界 / 二选一 / quote 回查。result 可为投影后的 result.json。"""
    issues = []
    model_candidates = (model or {}).get("candidates", [])
    res_candidates = (result or {}).get("result", [])
    res_ids = {c.get("candidate_id") for c in res_candidates if isinstance(c, dict)}
    model_ids = {c.get("candidate_id") for c in model_candidates if isinstance(c, dict)}
    if len(res_candidates) != len(model_candidates):
        issues.append({"problem": f"result 候选数 {len(res_candidates)} 与模型 {len(model_candidates)} 不一致"})
    missing = model_ids - res_ids
    extra = res_ids - model_ids
    if missing:
        issues.append({"problem": "result 缺失候选: " + ",".join(sorted(str(x) for x in missing))})
    if extra:
        issues.append({"problem": "result 越界候选（扩大范围）: " + ",".join(sorted(str(x) for x in extra))})
    for c in res_candidates:
        if not isinstance(c, dict):
            continue
        cid = c.get("candidate_id", "?")
        if c.get("verdict") not in VERDICTS:
            issues.append({"candidate_id": cid, "problem": "verdict 非二选一"})
        ev = c.get("evidence") or {}
        if not ev.get("anchor_quote"):
            issues.append({"candidate_id": cid, "problem": "evidence.anchor_quote 缺失"})
        if not ev.get("anchor_locator"):
            issues.append({"candidate_id": cid, "problem": "evidence.anchor_locator 缺失"})
    return issues


def check_result(result_path: str, model_path: str, work_dir: str):
    result, err = read_json_safe(result_path)
    model, _ = read_json_safe(model_path)
    if result is None:
        report = {"ok": False, "issues": [{"problem": "result.json 不可解析: " + str(err)}], "ts": now_ts()}
        _write_json(os.path.join(work_dir, "check_report.json"), report)
        return report
    issues = _coverage_issues(result, model)
    report = {"ok": len(issues) == 0, "issues": issues, "ts": now_ts()}
    _write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 投影与收口：由 candidate_model.json 生成 result/evidence（Step 3）
# --------------------------------------------------------------------------- #
def _project(model):
    rows = []
    ev_rows = []
    for c in model.get("candidates", []):
        a = c.get("anchor") or {}
        hd = c.get("handling_direction") or {}
        ctx = c.get("context") or {}
        rows.append({
            "candidate_id": c.get("candidate_id"),
            "verdict": c.get("verdict"),
            "observed_features": c.get("observed_features") or c.get("formal_triggers") or [],
            "contextual_function": c.get("contextual_function"),
            "evidence": {
                "anchor_locator": a.get("locator"),
                "anchor_quote": a.get("quote"),
                "context_quote": ctx.get("paragraph_text"),
                "evidence_chain": c.get("rationale"),
            },
            "handling_direction": hd,
        })
        ev_rows.append({
            "candidate_id": c.get("candidate_id"),
            "locator": a.get("locator"),
            "quote": a.get("quote"),
        })
    return rows, ev_rows


def _build_sources(model, result):
    docx = (model or {}).get("source_docx") or {}
    out = []
    if docx.get("path"):
        out.append({"kind": "docx", "path": docx.get("path"), "sha256": docx.get("sha256")})
    return out


def merge_reports(model_path: str, result_path: str, work_dir: str):
    model, m_err = read_json_safe(model_path)
    result, r_err = read_json_safe(result_path)
    if model is None or result is None:
        return {"ok": False, "error": f"model/result 缺失: {m_err or ''} {r_err or ''}"}
    vrep, _ = read_json_safe(os.path.join(work_dir, "evidence_report.json"))
    rows, ev_rows = _project(model)
    result["result"] = rows
    result["evidence"] = ev_rows
    result["sources"] = _build_sources(model, result)
    result["uncertainties"] = result.get("uncertainties", [])
    # 合并 evidence 报告问题进入 uncertainties（不覆盖已有说明）
    if vrep:
        for it in vrep.get("issues", []) + vrep.get("warnings", []):
            result["uncertainties"].append({"item": "evidence", "note": json.dumps(it, ensure_ascii=False)})
    result["uncertainty"] = result["uncertainties"]
    result["errors"] = list(result.get("errors", []))
    unresolved = [c for c in model.get("candidates", []) if c.get("status") == "unresolved"]
    if unresolved:
        result["uncertainties"].append({"item": "unresolved",
                                        "note": f"{len(unresolved)} 个候选未定位锚点"})
    # 投影后一致性（覆盖/越界/二选一/quote 回查）
    cov_issues = _coverage_issues(result, model)
    if cov_issues:
        for it in cov_issues:
            result["uncertainties"].append({"item": "check", "note": json.dumps(it, ensure_ascii=False)})
    _write_json(os.path.join(work_dir, "check_report.json"),
                {"ok": len(cov_issues) == 0, "issues": cov_issues, "ts": now_ts()})
    complete = (bool(rows)
                and (vrep or {}).get("ok") is True
                and not cov_issues
                and not unresolved)
    result["status"] = "complete" if complete else "partial"
    result["runtime"]["ended_at"] = now_ts()
    result["change_log"] = result.get("change_log", []) + [
        {"ts": now_ts(), "step": "merge",
         "note": f"投影 {len(rows)} 条结果；状态={result['status']}"}
    ]
    _write_json(result_path, result)
    return {"ok": True, "status": result["status"], "rows": len(rows)}


# --------------------------------------------------------------------------- #
# 自检：最小夹具全流程（空目录 / 坏 JSON / 正常夹具）
# --------------------------------------------------------------------------- #
def _make_mini_docx(path: str, highlighted: str):
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="' + W_NS + '"><w:body>'
           '<w:p><w:r><w:t>This is a normal preceding sentence. </w:t></w:r>'
           '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>' + highlighted + '</w:t></w:r>'
           '<w:r><w:t> The conclusion follows.</w:t></w:r></w:p>'
           '</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", doc)
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')


def _selfcheck_case(tmp: str, case_obj, docx_text: str, name: str):
    os.makedirs(os.path.join(tmp, "input"), exist_ok=True)
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    with open(os.path.join(tmp, "input", "case.json"), "w", encoding="utf-8") as f:
        json.dump(case_obj, f, ensure_ascii=False)
    _make_mini_docx(os.path.join(tmp, "input", "doc.docx"), docx_text)
    bootstrap_result(os.path.join(tmp, "input"), out, work)
    r, err = read_json_safe(os.path.join(out, "result.json"))
    assert r is not None, "result.json 未落盘: " + str(err)
    model, m_err = read_json_safe(os.path.join(work, "candidate_model.json"))
    assert model is not None, "candidate_model.json 未落盘: " + str(m_err)
    return out, work, model


def selfcheck():
    results = {}
    try:
        with tempfile.TemporaryDirectory(prefix="sk_selftest_") as tmp:
            # 1) 空目录
            empty_out = os.path.join(tmp, "empty_out")
            bootstrap_result(os.path.join(tmp, "empty_in"), empty_out, os.path.join(tmp, "empty_work"))
            r, _ = read_json_safe(os.path.join(empty_out, "result.json"))
            assert r and r.get("status") == "insufficient_evidence", "空目录未降级"
            results["empty_input"] = True

            # 2) 坏 JSON
            bad_in = os.path.join(tmp, "bad_in")
            os.makedirs(bad_in, exist_ok=True)
            with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
                f.write("{not valid json")
            bad_out = os.path.join(tmp, "bad_out")
            bootstrap_result(bad_in, bad_out, os.path.join(tmp, "bad_work"))
            r, _ = read_json_safe(os.path.join(bad_out, "result.json"))
            assert r is not None and r.get("status") in ("insufficient_evidence", "input_error"), "坏 JSON 未降级"
            results["bad_json"] = True

            # 3) 正常夹具：1 个候选，黄色高亮
            hl = "Importantly, the effect is limited to adults."
            case_obj = {"id": "TEST", "candidates": [{"candidate_id": "TEST-1", "text": hl}]}
            out, work, model = _selfcheck_case(tmp, case_obj, hl, "normal")
            assert len(model["candidates"]) == 1, "候选数应为 1"
            assert model["candidates"][0]["anchor"]["quote"] == hl, "anchor.quote 应等于原文逐字串"
            # 模拟 Agent 填写判断
            c = model["candidates"][0]
            c["formal_triggers"] = ["强调语", "程度副词"]
            c["contextual_function"] = "结论边界/适用条件"
            c["load_bearing"] = True
            c["protected_elements"] = ["适用人群边界"]
            c["verdict"] = "应保留"
            c["rationale"] = "该强调语承载适用人群边界，删去会丢失限定信息。"
            c["handling_direction"] = {"action": "保留该限定语，不删除", "preserve": ["适用人群边界"]}
            c["status"] = "judged"
            _write_json(os.path.join(work, "candidate_model.json"), model)
            vrep = validate_model(os.path.join(work, "candidate_model.json"), work)
            assert vrep.get("ok") is True, f"validate 未通过: {vrep}"
            mrep = merge_reports(os.path.join(work, "candidate_model.json"),
                                 os.path.join(out, "result.json"), work)
            assert mrep.get("ok") is True, "merge 未通过"
            r, _ = read_json_safe(os.path.join(out, "result.json"))
            assert r["status"] == "complete", "正常夹具应收口为 complete"
            assert r["result"][0]["verdict"] == "应保留", "投影 verdict 应等于模型"
            assert r["result"][0]["evidence"]["anchor_quote"] == hl, "evidence.anchor_quote 应逐字一致"
            results["normal_flow"] = True
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "results": results, "error": f"{type(e).__name__}: {e}"}
    return {"ok": all(results.values()), "results": results, "ts": now_ts()}


if __name__ == "__main__":
    rep = selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep.get("ok") else 1)
