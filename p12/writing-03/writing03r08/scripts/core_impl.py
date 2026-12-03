#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""保真改写（fidelity rewrite）Skill 的共享实现。仅依赖 Python 标准库。

职责（只做脚手架、提取、校验与收口，不生成科研内容）：
  - 输入发现与容错读取（BOM / 坏编码 / 坏 JSON）
  - .docx 段落与黄色高亮提取（zipfile + ElementTree，含批注/脚注/尾注标记）
  - 编号目标段（E01–E08，公开开发案例 E01–E09）发现
  - result.json 骨架落盘（先落盘、再增量）
  - evidence / check / merge 三类复核
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

TARGET_RE = re.compile(r"\bE0[1-9]\b")
STATUS_VALUES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")
DIMENSIONS = ("fact", "evidence", "expression", "boundary", "delivery")
CHECK_STATUS = ("preserved", "adjusted", "needs_review", "locked", "added", "removed")
# 本题统一输出字段（task.md 二节：case_id/result/evidence/status/uncertainties）
DEFAULT_CONTRACT = ["result", "evidence", "status", "uncertainties"]
TEXT_EXTS = {".md", ".txt", ".rst", ".tex", ".csv", ".json", ".jsonl"}
HIGHLIGHT_FILLS = {"ffff00", "fff200", "ffff99", "ffff33", "yellow", "ffe600"}


# --------------------------------------------------------------------------- 基础工具
def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path):
    if not os.path.isfile(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return None
    return None


def read_json(path):
    txt = read_text(path)
    if txt is None:
        return None
    try:
        return json.loads(txt)
    except (json.JSONDecodeError, ValueError):
        return {"__parse_error__": True, "path": path, "head": txt[:400]}


def write_text(path, text):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


# --------------------------------------------------------------------------- .docx 提取
def _run_highlighted(rpr) -> bool:
    if rpr is None:
        return False
    hl = rpr.find(W + "highlight")
    if hl is not None:
        val = (hl.get(W + "val") or "").lower()
        if val and val != "none":
            return True
    shd = rpr.find(W + "shd")
    if shd is not None:
        fill = (shd.get(W + "fill") or "").lower()
        if fill in HIGHLIGHT_FILLS:
            return True
    return False


def _walk_block(node, texts, spans):
    tag = node.tag
    if tag == W + "r":
        hl = _run_highlighted(node.find(W + "rPr"))
        for child in node:
            if child.tag == W + "t":
                txt = child.text or ""
                if hl and txt:
                    start = len("".join(texts))
                    spans.append({"text": txt, "start": start, "end": start + len(txt)})
                texts.append(txt)
            elif child.tag == W + "tab":
                texts.append("\t")
            elif child.tag in (W + "br", W + "cr"):
                texts.append("\n")
        return
    if tag in (W + "pPr", W + "del"):
        return  # 段落属性与已删除修订文本不计入
    for child in node:
        if child.tag == W + "rPr":
            continue
        _walk_block(child, texts, spans)


def _extract_wt_text(xml_bytes):
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return ""
    parts = []
    for t in root.iter(W + "t"):
        if t.text:
            parts.append(t.text)
    return "".join(parts)


def extract_docx(path):
    """返回 {paragraphs, paragraph_count, supplementary_text, error}。"""
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                return {"error": "docx 缺少 word/document.xml", "paragraphs": [], "paragraph_count": 0, "supplementary_text": ""}
            xml = zf.read("word/document.xml")
            supplementary = ""
            for part in ("word/comments.xml", "word/footnotes.xml", "word/endnotes.xml"):
                if part in names:
                    supplementary += _extract_wt_text(zf.read(part))
    except (zipfile.BadZipFile, OSError) as exc:
        return {"error": "无法解析 docx：%s" % exc, "paragraphs": [], "paragraph_count": 0, "supplementary_text": ""}
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        return {"error": "document.xml 解析失败：%s" % exc, "paragraphs": [], "paragraph_count": 0, "supplementary_text": ""}
    paragraphs = []
    for p in root.iter(W + "p"):
        texts, spans = [], []
        _walk_block(p, texts, spans)
        paragraphs.append({
            "index": len(paragraphs),
            "text": "".join(texts),
            "highlighted_spans": spans,
        })
    return {"paragraphs": paragraphs, "paragraph_count": len(paragraphs), "supplementary_text": supplementary}


# --------------------------------------------------------------------------- 输入发现
def _is_material(name):
    ext = os.path.splitext(name)[1].lower()
    return ext in {".docx", ".doc", ".md", ".txt", ".rst", ".tex", ".pdf", ".json", ".jsonl", ".csv"}


_SKIP_NAMES = {
    "case.json", "input.json", "task.md", "result.json", "materials_extracted.json",
    "material_index.json", "targets.json", "contract_meta.json",
    "evidence_report.json", "check_report.json",
}


def discover_materials(*dirs):
    found, seen = [], set()
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for fn in sorted(files):
                if not _is_material(fn):
                    continue
                if fn.lower() in _SKIP_NAMES:
                    continue
                p = os.path.join(root, fn)
                if p in seen:
                    continue
                seen.add(p)
                found.append(p)
    return found


def load_inputs(input_dir):
    case, case_path = None, None
    for cand in ("case.json", "input.json"):
        p = os.path.join(input_dir, cand)
        if os.path.isfile(p):
            case, case_path = read_json(p), p
            break
    if case is None:
        try:
            names = sorted(os.listdir(input_dir))
        except OSError:
            names = []
        for fn in names:
            if fn.lower().endswith(".json"):
                p = os.path.join(input_dir, fn)
                d = read_json(p)
                if isinstance(d, dict) and any(k in d for k in ("id", "case_id", "output_contract", "targets", "edits", "manuscript")):
                    case, case_path = d, p
                    break
    task_text = read_text(os.path.join(input_dir, "task.md"))
    return case, task_text, case_path


def _find_embedded_docx(case, work_materials_dir):
    """case.json 内可能内嵌 base64 编码的 docx（zip 魔数 PK）。"""
    found = []
    def walk(obj):
        if isinstance(obj, str):
            s = obj.strip()
            if len(s) > 200 and s.startswith("UEsDB"):
                try:
                    raw = base64.b64decode(s)
                except Exception:
                    return
                if raw[:2] == b"PK":
                    out = os.path.join(work_materials_dir, "embedded_%d.docx" % (len(found) + 1))
                    os.makedirs(work_materials_dir, exist_ok=True)
                    with open(out, "wb") as fh:
                        fh.write(raw)
                    found.append(out)
        elif isinstance(obj, dict):
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(case)
    return found


def extract_case_id(case, case_path):
    if isinstance(case, dict):
        for k in ("id", "case_id", "caseId", "case"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if case_path:
        return os.path.splitext(os.path.basename(case_path))[0]
    return "unknown"


def _collect_strings(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_strings(v, out)


def discover_targets(case, task_text, extracted):
    ids = {}
    for doc in extracted:
        for p in doc.get("paragraphs", []):
            txt = p.get("text", "")
            for m in TARGET_RE.finditer(txt):
                tid = m.group(0)
                if tid not in ids:
                    hl = "".join(s.get("text", "") for s in p.get("highlighted_spans", []))
                    ids[tid] = {
                        "target_id": tid,
                        "locator": "%s#p%d" % (doc.get("file", ""), p.get("index", 0)),
                        "paragraph_text": txt.strip(),
                        "highlighted_text": hl.strip(),
                    }
        sup = doc.get("supplementary_text", "")
        for m in TARGET_RE.finditer(sup or ""):
            ids.setdefault(m.group(0), {
                "target_id": m.group(0),
                "locator": "%s#comments/footnotes（需人工定位正文段落）" % doc.get("file", ""),
                "paragraph_text": "",
                "highlighted_text": "",
            })
    blob = []
    _collect_strings(case, blob)
    if task_text:
        blob.append(task_text)
    for s in blob:
        if len(s) > 50000:
            continue
        for m in TARGET_RE.finditer(s):
            ids.setdefault(m.group(0), {
                "target_id": m.group(0),
                "locator": "case.json/task.md（需人工定位）",
                "paragraph_text": "",
                "highlighted_text": "",
            })
    return [ids[t] for t in sorted(ids)]


def contract_fields_of(case):
    if not isinstance(case, dict):
        return list(DEFAULT_CONTRACT)
    oc = case.get("output_contract") or case.get("outputContract")
    fields = []
    if isinstance(oc, dict):
        fields = [k for k in oc.keys() if k]
    elif isinstance(oc, list):
        for x in oc:
            if isinstance(x, str):
                fields.append(x)
            elif isinstance(x, dict):
                fields.append(x.get("name") or x.get("field") or x.get("key") or "")
        fields = [f for f in fields if f]
    for b in DEFAULT_CONTRACT:
        if b not in fields:
            fields.append(b)
    return fields


def detect_language(targets):
    cjk = latin = 0
    for t in targets:
        for ch in (t.get("paragraph_text") or "")[:500]:
            if "\u4e00" <= ch <= "\u9fff":
                cjk += 1
            elif ch.isascii() and ch.isalpha():
                latin += 1
    return "zh" if cjk >= latin else "en"


def empty_index():
    return {"materials": [], "claims": [], "citations": [], "conflicts": [], "gaps": []}


# --------------------------------------------------------------------------- 结果骨架
def empty_result(case_id, status, reason=""):
    return {
        "case_id": case_id,
        "status": status,
        "status_reason": reason,
        "result": {"passages": [], "targets_total": 0, "targets_delivered": 0},
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "step": "init", "note": reason or "空输入骨架"}],
        "degradations": [],
        "errors": [],
        "runtime": {"started_at": now_iso(), "model": "", "seed": "", "requests_used": 0},
    }


def build_skeleton(case_id, targets, contract_fields):
    passages = []
    for t in targets:
        passages.append({
            "target_id": t["target_id"],
            "locator": t.get("locator", ""),
            "original": t.get("paragraph_text", ""),
            "highlighted": t.get("highlighted_text", ""),
            "diagnosis": {},
            "replacement": "",
            "fidelity_checklist": [],
            "unchanged": False,
            "unchanged_reason": "",
        })
    result = {
        "case_id": case_id,
        "status": "partial",
        "status_reason": "骨架落盘，待逐段改写与核对",
        "result": {
            "language": detect_language(targets),
            "targets_total": len(targets),
            "targets_delivered": 0,
            "passages": passages,
            "out_of_scope_note": "未编号段落未改动，仅作只读上下文。",
        },
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "step": "init", "note": "骨架落盘：%d 个目标段" % len(targets)}],
        "degradations": [],
        "errors": [],
        "runtime": {"started_at": now_iso(), "model": "", "seed": "", "requests_used": 0},
    }
    for f in contract_fields:
        if f not in result:
            result[f] = [] if f in ("evidence", "sources", "uncertainties") else None
    return result


# --------------------------------------------------------------------------- init
def bootstrap_result(input_dir, output_dir, work_dir):
    report = {"ok": True, "errors": [], "degradations": [], "steps": ["init"]}
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    case, task_text, case_path = load_inputs(input_dir)
    parse_error = isinstance(case, dict) and case.get("__parse_error__")

    if (case is None or case == {}) and not task_text:
        write_json(os.path.join(output_dir, "result.json"),
                   empty_result("unknown", "insufficient_evidence", "输入目录无可解析的 case.json/task.md"))
        write_json(os.path.join(work_dir, "material_index.json"), empty_index())
        write_json(os.path.join(work_dir, "targets.json"), {"targets": [], "note": "未发现编号目标段"})
        report["degradations"].append("空输入，产出 insufficient_evidence")
        return report

    case_id = extract_case_id(case, case_path)

    if parse_error:
        write_json(os.path.join(output_dir, "result.json"),
                   empty_result(case_id, "input_error", "case.json 无法解析：%s" % case.get("head", "")[:160]))
        write_json(os.path.join(work_dir, "material_index.json"), empty_index())
        write_json(os.path.join(work_dir, "targets.json"), {"targets": [], "note": "case.json 解析失败"})
        report["errors"].append("case.json 无法解析")
        return report

    # 内嵌 docx（base64 → work/materials/）
    wm = os.path.join(work_dir, "materials")
    embedded = _find_embedded_docx(case, wm)
    if embedded:
        report["steps"].append("embedded_docx:%d" % len(embedded))

    materials = discover_materials(input_dir, wm)
    material_index = empty_index()
    extracted = []
    for path in materials:
        rel = os.path.relpath(path, input_dir)
        ext = os.path.splitext(path)[1].lower()
        entry = {"file": rel, "kind": ext.lstrip("."), "status": "ok", "error": None}
        if ext == ".docx":
            d = extract_docx(path)
            if d.get("error"):
                entry["status"], entry["error"] = "error", d["error"]
            else:
                entry["paragraph_count"] = d["paragraph_count"]
                extracted.append({"file": rel, "path": path, **d})
        elif ext in TEXT_EXTS:
            txt = read_text(path)
            if txt is None:
                entry["status"], entry["error"] = "error", "读取失败"
            else:
                entry["chars"] = len(txt)
                extracted.append({"file": rel, "path": path,
                                  "paragraphs": [{"index": 0, "text": txt, "highlighted_spans": []}],
                                  "paragraph_count": 1, "supplementary_text": ""})
        elif ext == ".pdf":
            entry["status"], entry["error"] = "deferred", "PDF 需 pdftotext/OCR，解析成功前标 [无法解析]"
        elif ext == ".doc":
            entry["status"], entry["error"] = "deferred", ".doc 需转换工具（antiword/Word），解析成功前标 [无法解析]"
        else:
            entry["status"], entry["error"] = "skipped", "未知格式"
        material_index["materials"].append(entry)

    write_json(os.path.join(work_dir, "materials_extracted.json"), extracted)
    write_json(os.path.join(work_dir, "material_index.json"), material_index)

    targets = discover_targets(case, task_text, extracted)
    write_json(os.path.join(work_dir, "targets.json"),
               {"targets": targets, "note": "发现 %d 个编号目标段；请逐段核对 locator 与原文后再改写" % len(targets)})

    contract_fields = contract_fields_of(case)
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case_id, "output_contract_fields": contract_fields,
        "started_at": now_iso(), "input_case_path": case_path or "",
    })

    result = build_skeleton(case_id, targets, contract_fields)
    if not targets:
        result["status"] = "insufficient_evidence"
        result["status_reason"] = "未在材料中发现编号目标段（E01–E08/E09）"
        result["uncertainties"].append("未发现编号目标段；若材料为 PDF/.doc 未解析，请先解析后重跑 init")
    write_json(os.path.join(output_dir, "result.json"), result)
    return report


# --------------------------------------------------------------------------- evidence
def validate_evidence(result_path, work_dir):
    result = read_json(result_path) or {}
    report = {"ok": True, "errors": [], "warnings": [], "passages": []}
    passages = (result.get("result") or {}).get("passages", [])
    for p in passages:
        pid = p.get("target_id", "?")
        pr = {"target_id": pid, "errors": [], "warnings": []}
        orig = (p.get("original") or "").strip()
        repl = (p.get("replacement") or "").strip()
        unchanged = bool(p.get("unchanged"))
        if not orig:
            pr["errors"].append("缺 original 原文，无法核对")
        if not repl and not unchanged:
            pr["errors"].append("缺 replacement，且未声明 unchanged")
        if repl and orig and repl == orig and not unchanged:
            pr["warnings"].append("replacement 与 original 完全一致且未声明 unchanged——可能未实际改写")
        if unchanged and not (p.get("unchanged_reason") or "").strip():
            pr["warnings"].append("unchanged 但未写 unchanged_reason")
        for item in p.get("fidelity_checklist", []):
            if not isinstance(item, dict):
                pr["errors"].append("fidelity_checklist 项不是对象")
                continue
            dim = item.get("dimension")
            if dim not in DIMENSIONS:
                pr["warnings"].append("核对维度未知：%s（应为 %s）" % (dim, "/".join(DIMENSIONS)))
            if not (item.get("original") or "").strip():
                pr["warnings"].append("核对项缺 original 对位原文")
            if item.get("status") not in CHECK_STATUS:
                pr["warnings"].append("核对项状态未知：%s" % item.get("status"))
        report["passages"].append(pr)
        if pr["errors"]:
            report["ok"] = False
    for e in result.get("evidence", []):
        if not isinstance(e, dict):
            report["warnings"].append("evidence 项不是对象")
            continue
        if not e.get("locator") or not (e.get("quote") or e.get("original")):
            report["warnings"].append("evidence 项缺 locator/quote：%s" % e.get("claim_id", "?"))
    return report


# --------------------------------------------------------------------------- check
def _collect_needs_review(result):
    needs = []
    passages = (result.get("result") or {}).get("passages", [])
    for p in passages:
        for it in p.get("fidelity_checklist", []):
            if isinstance(it, dict) and it.get("status") == "needs_review":
                needs.append((p.get("target_id", "?"), it.get("anchor") or it.get("original", "")[:40]))
    return needs


def check_consistency(result_path, work_dir):
    result = read_json(result_path) or {}
    report = {"ok": True, "errors": [], "warnings": [], "status_suggested": None}
    passages = (result.get("result") or {}).get("passages", [])
    targets = (read_json(os.path.join(work_dir, "targets.json")) or {}).get("targets", [])
    total = len(targets) or (result.get("result") or {}).get("targets_total", 0)
    delivered = sum(1 for p in passages if (p.get("replacement") or "").strip() or p.get("unchanged"))

    tids_expected = {t.get("target_id") for t in targets}
    tids_got = {p.get("target_id") for p in passages}
    missing = tids_expected - tids_got
    extra = tids_got - tids_expected
    if missing:
        report["errors"].append("缺目标段：%s" % sorted(missing))
    if extra:
        report["warnings"].append("出现未知目标段：%s" % sorted(extra))

    for p in passages:
        if p.get("unchanged"):
            continue
        dims = {it.get("dimension") for it in p.get("fidelity_checklist", []) if isinstance(it, dict)}
        miss = [d for d in ("fact", "evidence", "expression", "boundary") if d not in dims]
        if miss:
            report["warnings"].append("%s 核对表未覆盖维度：%s" % (p.get("target_id"), miss))

    needs = _collect_needs_review(result)
    if needs:
        unc = json.dumps(result.get("uncertainties", []), ensure_ascii=False) + json.dumps(result.get("pending_human", []), ensure_ascii=False)
        for tid, anchor in needs:
            if tid not in unc:
                report["warnings"].append("%s 存在 needs_review 项（%s）但未在 uncertainties/pending_human 说明" % (tid, anchor))

    if total > 0 and delivered >= total and not report["errors"]:
        report["status_suggested"] = "complete"
    else:
        report["status_suggested"] = "partial"

    report["delivered"] = delivered
    report["total"] = total
    if report["errors"]:
        report["ok"] = False
    return report


# --------------------------------------------------------------------------- merge
def merge_reports(result_path, work_dir):
    result = read_json(result_path) or {}
    ev = validate_evidence(result_path, work_dir)
    chk = check_consistency(result_path, work_dir)
    write_json(os.path.join(work_dir, "evidence_report.json"), ev)
    write_json(os.path.join(work_dir, "check_report.json"), chk)

    result.setdefault("sources", [])
    result.setdefault("uncertainties", [])
    result.setdefault("pending_human", [])
    result.setdefault("degradations", [])

    if chk.get("status_suggested") == "complete" and ev.get("ok"):
        result["status"] = "complete"
        result["status_reason"] = "全部目标段已交付并通过证据与一致性复核"
    elif result.get("status") not in ("insufficient_evidence", "input_error", "failed"):
        result["status"] = "partial"
        result["status_reason"] = result.get("status_reason") or "存在未交付目标段或未通过复核"

    passages = (result.get("result") or {}).get("passages", [])
    delivered = sum(1 for p in passages if (p.get("replacement") or "").strip() or p.get("unchanged"))
    result["result"]["targets_delivered"] = delivered

    cl = result.setdefault("change_log", [])
    if not cl or cl[-1].get("step") != "merge":
        cl.append({"ts": now_iso(), "step": "merge", "note": "合并 evidence/check 报告并回填状态"})
    write_json(result_path, result)
    return {"ok": ev.get("ok", True) and chk.get("ok", True),
            "status": result["status"], "delivered": delivered, "total": chk.get("total")}


# --------------------------------------------------------------------------- selfcheck
def make_minimal_docx():
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        '<w:p><w:r><w:t>背景段落（未编号，只读）。</w:t></w:r></w:p>'
        '<w:p><w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>E01</w:t></w:r>'
        '<w:r><w:t> 本文提出一种检测方案。</w:t></w:r></w:p>'
        '<w:p><w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>E02</w:t></w:r>'
        '<w:r><w:t> 拟验证三组指标。</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def selfcheck():
    tmp = tempfile.mkdtemp(prefix="fidelityrewrite_selftest_")
    checks = []
    try:
        # 1) 空输入
        d_in = os.path.join(tmp, "empty")
        os.makedirs(d_in)
        bootstrap_result(d_in, os.path.join(tmp, "out1"), os.path.join(tmp, "work1"))
        r1 = read_json(os.path.join(tmp, "out1", "result.json"))
        checks.append(("空输入→insufficient_evidence", bool(r1 and r1.get("status") == "insufficient_evidence")))

        # 2) 坏 JSON
        d_in2 = os.path.join(tmp, "badjson")
        os.makedirs(d_in2)
        write_text(os.path.join(d_in2, "case.json"), "{not valid json")
        bootstrap_result(d_in2, os.path.join(tmp, "out2"), os.path.join(tmp, "work2"))
        r2 = read_json(os.path.join(tmp, "out2", "result.json"))
        checks.append(("坏 JSON 不崩溃且记录错误", bool(r2 and r2.get("status") in ("input_error", "insufficient_evidence", "partial"))))

        # 3) 最小 docx：高亮 + 目标段发现
        d_in3 = os.path.join(tmp, "docx")
        os.makedirs(d_in3)
        write_json(os.path.join(d_in3, "case.json"), {"id": "C01", "output_contract": DEFAULT_CONTRACT})
        os.makedirs(os.path.join(d_in3, "materials"))
        docx_path = os.path.join(d_in3, "materials", "C01.docx")
        with open(docx_path, "wb") as fh:
            fh.write(make_minimal_docx())
        bootstrap_result(d_in3, os.path.join(tmp, "out3"), os.path.join(tmp, "work3"))
        ext = read_json(os.path.join(tmp, "work3", "materials_extracted.json"))
        tgt = read_json(os.path.join(tmp, "work3", "targets.json"))
        checks.append(("docx 提取段落数≥2", bool(ext and ext[0].get("paragraph_count", 0) >= 2)))
        checks.append(("目标段 E01 发现", any(t["target_id"] == "E01" for t in tgt.get("targets", []))))

        # 4) 合成结果跑 evidence/check/merge
        res4 = {
            "case_id": "C01", "status": "partial",
            "result": {"targets_total": 2, "targets_delivered": 1, "passages": [{
                "target_id": "E01", "locator": "C01.docx#p1",
                "original": "E01 本文提出一种检测方案。",
                "replacement": "本文提出的检测方案包括三个阶段。",
                "unchanged": False, "unchanged_reason": "",
                "fidelity_checklist": [
                    {"dimension": "fact", "anchor": "检测方案", "original": "检测方案", "replacement": "检测方案", "status": "preserved"},
                    {"dimension": "evidence", "anchor": "提出", "original": "提出", "replacement": "提出", "status": "preserved"},
                    {"dimension": "expression", "anchor": "套话压缩", "original": "本文提出一种检测方案", "replacement": "本文提出的检测方案包括三个阶段", "status": "adjusted"},
                    {"dimension": "boundary", "anchor": "范围", "original": "未编号段未改动", "replacement": "未编号段未改动", "status": "locked"},
                ],
            }]},
            "evidence": [{"claim_id": "E01.1", "locator": "C01.docx#p1", "quote": "检测方案"}],
            "sources": [], "uncertainties": [], "pending_human": [], "change_log": [], "degradations": [], "errors": [],
            "runtime": {"started_at": now_iso()},
        }
        res4_dir = os.path.join(tmp, "res4")
        write_json(os.path.join(res4_dir, "result.json"), res4)
        ev = validate_evidence(os.path.join(res4_dir, "result.json"), tmp)
        chk = check_consistency(os.path.join(res4_dir, "result.json"), tmp)
        checks.append(("evidence 校验可运行", isinstance(ev, dict) and "ok" in ev))
        checks.append(("check 校验可运行", isinstance(chk, dict) and "ok" in chk))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"ok": all(ok for _, ok in checks),
            "checks": [{"name": n, "pass": p} for n, p in checks]}
