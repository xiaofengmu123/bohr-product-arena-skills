#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 保真改写 Skill 的共享实现（仅 Python 标准库）。

本模块只做确定性工作：输入发现、docx 段落/高亮解析、目标定位、结果骨架落盘、
数字/引文/锁定段/守卫校验、字段与完整性检查、报告合并、最小自检。
它不生成任何改写文本；改写与诊断由模型按 SKILL.md 完成。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w(tag: str) -> str:
    return "{%s}%s" % (W_NS, tag)


# 题目统一输出字段（task.md 第二节）；其余为 Skill 附加字段。
CONTRACT_FIELDS = ["case_id", "result", "evidence", "status", "uncertainties"]
ADDITIONAL_FIELDS = ["sources", "pending_human", "change_log", "errors", "degradations", "runtime"]
ALLOWED_STATUS = ["complete", "partial", "insufficient_evidence", "input_error", "failed"]

# 八大保真守卫（对应题目 R1/R2 子项）。
FIDELITY_GUARDS = [
    "研究状态与对象",
    "数据及比较基准",
    "术语与定义",
    "方法步骤与方向",
    "引文与归属",
    "共同前提与否定范围",
    "观测/解释/方案/示例区分",
    "结论强度与适用边界",
]

TARGET_RE = re.compile(r"\bE(?:0[1-9]|[1-9][0-9])\b")
CASE_RE = re.compile(r"\b(C0[1-9]|P0[1-9])\b", re.I)
NUMBER_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)*(?:\s*[eE][-+]?\d+)?")
CITE_RE = re.compile(r"\[\d+(?:\s*[,，;；\-–]\s*\d+)*\]|[(（][^()（）]{2,80}?\d{4}[a-z]?[)）]")
HIGHLIGHT_COLORS = {"yellow", "lightyellow", "red", "pink", "cyan", "green", "grey", "gray"}


def now_ts() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read_text_safe(path: str) -> str:
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return ""
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def load_json_safe(path: str, errors=None) -> dict:
    text = read_text_safe(path)
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except Exception as exc:  # noqa: BLE001 —— 坏 JSON 降级为空对象并记录
        if errors is not None:
            errors.append({"file": os.path.basename(path), "error": "JSON 解析失败: %s" % exc})
        return {}


def discover_inputs(input_dir: str) -> dict:
    found = {"case_json": None, "task_md": None, "docx": [], "json": [], "other": []}
    if not input_dir or not os.path.isdir(input_dir):
        return found
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in {".git", "__pycache__"}]
        for name in files:
            p = os.path.join(root, name)
            low = name.lower()
            if low == "case.json":
                found["case_json"] = found["case_json"] or p
            elif low == "task.md":
                found["task_md"] = found["task_md"] or p
            elif low.endswith(".docx"):
                found["docx"].append(p)
            elif low.endswith(".json"):
                found["json"].append(p)
            else:
                found["other"].append(p)
    return found


def extract_case_id(case: dict, discovered: dict) -> str:
    for key in ("case_id", "id"):
        v = case.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    for p in discovered["docx"] + discovered["json"]:
        m = CASE_RE.search(os.path.basename(p))
        if m:
            return m.group(1).upper()
    if discovered["case_json"]:
        stem = os.path.splitext(os.path.basename(discovered["case_json"]))[0]
        if stem and stem.lower() != "case":
            return stem
    return "unknown"


def extract_docx_paragraphs(path: str):
    """解析 docx 段落，返回 (paragraphs, error)。paragraphs=[{index,text,highlighted}]。"""
    try:
        with zipfile.ZipFile(path) as z:
            if "word/document.xml" not in z.namelist():
                return None, "docx 内无 word/document.xml"
            data = z.read("word/document.xml")
    except Exception as exc:  # noqa: BLE001
        return None, "解压失败: %s" % exc
    try:
        root = ET.fromstring(data)
    except Exception as exc:  # noqa: BLE001
        return None, "XML 解析失败: %s" % exc
    paras = []
    for i, p in enumerate(root.iter(_w("p")), start=1):
        parts = [t.text for t in p.iter(_w("t")) if t.text]
        highlighted = False
        for hl in p.iter(_w("highlight")):
            val = (hl.get("val") or "").lower()
            if val in HIGHLIGHT_COLORS:
                highlighted = True
                break
        text = "".join(parts).strip()
        paras.append({"index": i, "text": text, "highlighted": highlighted})
    return paras, None


def find_targets(paras: list) -> list:
    out = []
    for p in paras:
        m = TARGET_RE.search(p["text"])
        if m or p["highlighted"]:
            out.append({
                "target_id": m.group(0) if m else None,
                "paragraph": p["index"],
                "text": p["text"],
                "highlighted": p["highlighted"],
            })
    return out


def build_contract(case: dict) -> dict:
    oc = case.get("output_contract")
    fields = list(CONTRACT_FIELDS)
    if isinstance(oc, dict) and oc:
        fields = [k for k in oc.keys() if isinstance(k, str)] or fields
    elif isinstance(oc, list) and oc:
        fields = [k for k in oc if isinstance(k, str)] or fields
    defaults = {
        "case_id": None,
        "result": {"deliverable": None, "targets": []},
        "evidence": [],
        "status": "partial",
        "uncertainties": [],
    }
    contract = {}
    for f in fields:
        if f == "case_id":
            continue
        contract[f] = defaults.get(f, None)
    return contract


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    discovered = discover_inputs(input_dir)
    errors = []
    case = {}
    if discovered["case_json"]:
        case = load_json_safe(discovered["case_json"], errors)
    case_id = extract_case_id(case, discovered)
    skeleton = {
        "case_id": case_id,
        **build_contract(case),
        "sources": [],
        "pending_human": [],
        "change_log": [{"ts": now_ts(), "step": "init", "note": "partial 结果骨架落盘"}],
        "errors": list(errors),
        "degradations": [],
        "runtime": {"started_at": now_ts(), "input_dir": input_dir},
    }
    if errors:
        skeleton["status"] = "input_error"
    elif not discovered["docx"] and not discovered["json"] and not discovered["other"]:
        skeleton["status"] = "insufficient_evidence"
        skeleton.setdefault("uncertainties", []).append(
            {"kind": "missing_material", "note": "未发现 docx/json 材料，无法进行保真改写"})
    result_path = os.path.join(output_dir, "result.json")
    write_json(result_path, skeleton)
    meta = {
        "input_dir": input_dir, "output_dir": output_dir, "work_dir": work_dir,
        "discovered": discovered, "contract_fields": build_contract(case),
    }
    write_json(os.path.join(work_dir, "contract_meta.json"), meta)
    return skeleton


def build_index(input_dir: str, work_dir: str) -> dict:
    discovered = discover_inputs(input_dir)
    entries = []
    errors = []
    for path in discovered["docx"]:
        paras, err = extract_docx_paragraphs(path)
        if err is not None:
            errors.append({"file": os.path.basename(path), "error": err})
            entries.append({"file": os.path.basename(path), "path": path, "status": "无法解析", "error": err})
            continue
        entries.append({
            "file": os.path.basename(path), "path": path, "status": "ok",
            "paragraphs": paras,
            "targets": find_targets(paras),
        })
    for path in discovered["json"]:
        data = load_json_safe(path)
        entries.append({
            "file": os.path.basename(path), "path": path, "status": "ok", "kind": "json",
            "keys": list(data.keys()) if isinstance(data, dict) else None,
            "preview": json.dumps(data, ensure_ascii=False)[:2000],
        })
    index = {
        "created_at": now_ts(),
        "entries": entries,
        "errors": errors,
        "target_count": sum(len(e.get("targets", [])) for e in entries if e.get("status") == "ok"),
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)
    return index


def _targets_of(result: dict) -> list:
    r = result.get("result")
    if isinstance(r, dict):
        t = r.get("targets")
        if isinstance(t, list):
            return t
    return []


def validate_fidelity(result_path: str, index_path: str, work_dir: str) -> dict:
    result = load_json_safe(result_path)
    report = {"targets": [], "issues": [], "ok": False}
    targets = _targets_of(result)
    for unit in targets:
        tid = unit.get("target_id")
        orig = unit.get("original_text") or ""
        repl = unit.get("replacement_text") or ""
        issues = []
        if not orig:
            issues.append({"kind": "missing_original", "note": "缺少逐字原文"})
        if not repl:
            issues.append({"kind": "missing_replacement", "note": "缺少可替换改写稿"})
        for n in [x for x in NUMBER_RE.findall(orig) if re.search(r"\d", x)]:
            if n not in repl:
                issues.append({"kind": "number_missing", "value": n, "note": "改写稿未保留原数字/数值"})
        for c in CITE_RE.findall(orig):
            if c not in repl:
                issues.append({"kind": "citation_missing", "value": c, "note": "改写稿未保留引文落点"})
        for seg in unit.get("locked_segments") or []:
            if isinstance(seg, str) and seg and seg not in repl:
                issues.append({"kind": "locked_segment_missing", "value": seg, "note": "锁定段未被逐字保留"})
        guard_names = [g.get("guard") for g in (unit.get("fidelity_check") or []) if isinstance(g, dict)]
        for g in FIDELITY_GUARDS:
            if g not in guard_names:
                issues.append({"kind": "guard_missing", "value": g, "note": "保真核对表缺该守卫项"})
        report["targets"].append({"target_id": tid, "issues": issues, "ok": not issues})
    report["issues"] = [i for t in report["targets"] for i in t["issues"]]
    if not targets:
        report["issues"].append({"kind": "no_targets", "note": "result.targets 为空，未交付任何改写单元"})
    report["ok"] = bool(targets) and all(t["ok"] for t in report["targets"])
    write_json(os.path.join(work_dir, "fidelity_report.json"), report)
    return report


def _indexed_ids(index: dict) -> set:
    ids = set()
    for e in index.get("entries", []):
        for t in e.get("targets", []):
            if t.get("target_id"):
                ids.add(t["target_id"])
    return ids


def check_result(result_path: str, index_path: str, work_dir: str) -> dict:
    result = load_json_safe(result_path)
    index = load_json_safe(index_path) if index_path and os.path.isfile(index_path) else {}
    report = {"checks": [], "issues": [], "ok": False}
    if not result:
        report["issues"].append({"kind": "unreadable_result", "note": "result.json 为空或不可解析"})
        write_json(os.path.join(work_dir, "check_report.json"), report)
        return report
    if not result.get("case_id"):
        report["issues"].append({"kind": "missing_case_id", "note": "缺少 case_id"})
    for f in CONTRACT_FIELDS:
        if f not in result:
            report["issues"].append({"kind": "missing_field", "value": f, "note": "缺统一输出字段"})
    for f in ("sources", "pending_human", "change_log"):
        if f not in result:
            report["issues"].append({"kind": "missing_field", "value": f, "note": "缺附加字段"})
    st = result.get("status")
    if st not in ALLOWED_STATUS:
        report["issues"].append({"kind": "bad_status", "value": st, "note": "状态不在允许集合内"})
    targets = _targets_of(result)
    indexed_ids = _indexed_ids(index)
    target_ids = [t.get("target_id") for t in targets]
    for tid in target_ids:
        if tid and tid not in indexed_ids:
            report["issues"].append({"kind": "unindexed_target", "value": tid, "note": "改写目标不在材料索引中"})
    missing = sorted(tid for tid in indexed_ids if tid not in target_ids)
    if missing:
        report["issues"].append({"kind": "target_not_delivered", "value": missing, "note": "索引中的目标未交付改写"})
    if st == "complete" and (not result.get("result", {}).get("deliverable") if isinstance(result.get("result"), dict) else True):
        report["issues"].append({"kind": "complete_without_deliverable", "note": "标 complete 但缺 deliverable 路径"})
    report["ok"] = not report["issues"]
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


def _append_unique(lst: list, item: dict) -> None:
    if item not in lst:
        lst.append(item)


def merge_reports(result_path: str, work_dir: str) -> dict:
    result = load_json_safe(result_path)
    if not result:
        result = {"case_id": "unknown", "status": "failed"}
    fid = load_json_safe(os.path.join(work_dir, "fidelity_report.json"))
    chk = load_json_safe(os.path.join(work_dir, "check_report.json"))
    result.setdefault("sources", [])
    result.setdefault("pending_human", [])
    result.setdefault("uncertainties", [])
    result.setdefault("change_log", [])
    result.setdefault("errors", [])
    for rep in (fid, chk):
        for issue in rep.get("issues", []):
            if issue.get("kind") in ("number_missing", "citation_missing", "locked_segment_missing",
                                     "guard_missing", "target_not_delivered", "unindexed_target"):
                _append_unique(result["pending_human"], {"kind": issue.get("kind"), "detail": issue})
            elif issue.get("kind") in ("missing_material", "conflict", "scope", "unreadable_result"):
                _append_unique(result["uncertainties"], {"kind": issue.get("kind"), "detail": issue})
            else:
                _append_unique(result["uncertainties"], {"kind": issue.get("kind"), "detail": issue})
    for t in fid.get("targets", []):
        if t.get("issues"):
            _append_unique(result["pending_human"], {"target_id": t.get("target_id"), "issues": t["issues"]})
    result["change_log"].append({"ts": now_ts(), "step": "merge", "note": "合并 fidelity/check 报告"})
    # 状态收敛：complete 仅在无悬空、无缺口、无待核且产物齐全时成立。
    if result.get("status") in ("insufficient_evidence", "input_error", "failed"):
        pass
    elif chk.get("ok") and fid.get("ok") and not result["pending_human"] and not result["uncertainties"]:
        result["status"] = "complete"
    else:
        result["status"] = "partial"
    result["runtime"] = dict(result.get("runtime") or {})
    result["runtime"]["finished_at"] = now_ts()
    write_json(result_path, result)
    return result


def _make_minimal_docx(path: str, paragraphs: list) -> None:
    body = []
    for text, hl in paragraphs:
        rpr = '<w:rPr><w:highlight w:val="yellow"/></w:rPr>' if hl else ""
        body.append('<w:p><w:r>%s<w:t xml:space="preserve">%s</w:t></w:r></w:p>'
                    % (rpr, _xml_escape(text)))
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body>%s</w:body></w:document>' % "".join(body))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)


def selfcheck() -> dict:
    base = tempfile.mkdtemp(prefix="frd_selfcheck_")
    cases = {}
    detail = []

    def _full_pipeline() -> bool:
        ind = os.path.join(base, "in_full")
        out = os.path.join(base, "out_full")
        wrk = os.path.join(base, "work_full")
        os.makedirs(ind, exist_ok=True)
        write_json(os.path.join(ind, "case.json"), {"case_id": "C01", "output_contract": CONTRACT_FIELDS})
        write_text(os.path.join(ind, "task.md"), "# 保真改写自检\n处理 E01，未编号段落不改。\n")
        _make_minimal_docx(os.path.join(ind, "C01_固定案例.docx"), [
            ("未编号段落，不在编辑范围。", False),
            ("E01 拟验证叶片检测精度达到 ±2 mm。", True),
            ("未编号段落。", False),
        ])
        result = bootstrap_result(ind, out, wrk)
        build_index(ind, wrk)
        result["result"] = {
            "deliverable": os.path.join(out, "rewrite.md"),
            "targets": [{
                "target_id": "E01",
                "locator": {"file": "C01_固定案例.docx", "paragraph": 2},
                "original_text": "E01 拟验证叶片检测精度达到 ±2 mm。",
                "diagnosis": ["抽象表态落到具体命题"],
                "replacement_text": "E01 拟验证：叶片检测精度达到 ±2 mm。",
                "fidelity_check": [{"guard": g, "original": "拟验证", "preserved": True,
                                    "evidence": "改写保留“拟验证”待验证状态"} for g in FIDELITY_GUARDS],
                "status": "complete",
            }],
        }
        rp = os.path.join(out, "result.json")
        write_json(rp, result)
        fid = validate_fidelity(rp, os.path.join(wrk, "material_index.json"), wrk)
        chk = check_result(rp, os.path.join(wrk, "material_index.json"), wrk)
        merged = merge_reports(rp, wrk)
        if merged.get("case_id") != "C01":
            detail.append("case_id 未正确推断")
            return False
        if not fid.get("ok") or not chk.get("ok"):
            detail.append("全流程校验未通过: fid=%s chk=%s" % (fid.get("ok"), chk.get("ok")))
            return False
        return merged.get("status") in ("complete", "partial")

    def _empty_input() -> bool:
        ind = os.path.join(base, "in_empty")
        os.makedirs(ind, exist_ok=True)
        s = bootstrap_result(ind, os.path.join(base, "out_empty"), os.path.join(base, "work_empty"))
        return s.get("status") == "insufficient_evidence"

    def _bad_json() -> bool:
        ind = os.path.join(base, "in_bad")
        os.makedirs(ind, exist_ok=True)
        write_text(os.path.join(ind, "case.json"), "{not valid json")
        s = bootstrap_result(ind, os.path.join(base, "out_bad"), os.path.join(base, "work_bad"))
        return s.get("status") == "input_error" and s.get("errors")

    def _missing_dir() -> bool:
        s = bootstrap_result(os.path.join(base, "does_not_exist"),
                             os.path.join(base, "out_missing"), os.path.join(base, "work_missing"))
        return s.get("status") == "insufficient_evidence"

    for name, fn in (("full_pipeline", _full_pipeline), ("empty_input", _empty_input),
                     ("bad_json", _bad_json), ("missing_dir", _missing_dir)):
        try:
            cases[name] = bool(fn())
        except Exception as exc:  # noqa: BLE001
            cases[name] = False
            detail.append("%s 抛异常: %s" % (name, exc))
    ok = all(cases.values())
    return {"ok": ok, "cases": cases, "detail": "; ".join(detail)}
