#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 语境判别 Skill 的共享实现（纯标准库）。

架构差异化设计（相对通用学术写作参考包）：
1. Docx-first：直接解析 Word 文档（zipfile + ElementTree），提取段落、分句与高亮锚点，
   候选锚点天然来自 <w:highlight>，不依赖文件名或领域标签，也不面向 PDF/OCR。
2. 单一中间表示（IR）：case_ir.json 把候选清单、锚点逐字 quote、locator、前后句上下文
   合并为一套规范结构；撰写与校验都只面向这一结构，而非“材料索引 + 稿件”两套对象。
3. 校验顺序优先最高权重项：先校验“输出契约 + 二元覆盖”，再校验“六要素 + quote 可回溯
   + 边界不越界”，最后合并。R1（二元判断，50 分）缺项/多判/空值被最先阻断。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

VERDICT_KEEP = "应保留"
VERDICT_REVISE = "应修改"
VERDICT_ALIASES = {
    "应保留": VERDICT_KEEP,
    "应修改": VERDICT_REVISE,
    "keep": VERDICT_KEEP,
    "retain": VERDICT_KEEP,
    "revise": VERDICT_REVISE,
    "modify": VERDICT_REVISE,
}

DOC_EXTS = (".docx", ".doc", ".md", ".txt", ".json", ".pdf")
CONTROL_NAMES = {
    "case.json", "task.md", "task-instruction.txt",
    "output-requirements.md", "output_requirements.md",
}
ID_KEYS = ("candidate_id", "candidateId", "id", "no", "number", "编号", "候选编号", "key")
LIST_KEYS = ("candidates", "candidate_list", "candidateList", "items", "候选", "候选清单", "anchors", "checklist")


def _qn(tag: str) -> str:
    return "{%s}%s" % (W_NS, tag)


def now_ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def read_text_safe(path: str, max_bytes: int = 4 * 1024 * 1024):
    """按 utf-8-sig/gb18030/latin-1 顺序容错读取文本，超限返回 (None, 'size_limit')。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_limit"
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, "read_error:" + str(e)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), None


def read_json_safe(path: str):
    """读取 JSON，坏 JSON/坏编码返回 (None, 错误串)，绝不抛异常。"""
    text, err = read_text_safe(path)
    if err is not None:
        return None, "read_error:" + err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, "json_error:" + str(e)


def write_json(path: str, obj) -> None:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def infer_case_id(input_dir: str) -> str:
    """从 task.md 或文件名推断 C0X/P0X 案例编号，找不到回退 'CASE'。"""
    tm = os.path.join(input_dir, "task.md")
    if os.path.exists(tm):
        text, err = read_text_safe(tm)
        if err is None and text:
            m = re.search(r"\b(C0[123]|P0[1-9])\b", text)
            if m:
                return m.group(1)
    try:
        names = os.listdir(input_dir)
    except OSError:
        names = []
    for fn in sorted(names):
        m = re.search(r"(C0[123]|P0[1-9])", fn, re.IGNORECASE)
        if m:
            return m.group(1).upper()
    return "CASE"


def discover_materials(input_dir: str):
    """扫描输入目录，返回文件清单（含路径/名/扩展名）。"""
    found = []
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            low = fn.lower()
            ext = os.path.splitext(low)[1]
            if ext in DOC_EXTS or ext == ".csv" or ext == ".yaml" or ext == ".yml":
                found.append({
                    "path": os.path.join(root, fn),
                    "name": fn,
                    "ext": ext,
                    "kind": "control" if low in CONTROL_NAMES else "material",
                })
    return found


def normalize_contract(contract):
    """把 output_contract 归一化为字段名列表。"""
    if isinstance(contract, dict):
        return [k for k in contract.keys() if isinstance(k, str)]
    if isinstance(contract, list):
        return [str(x) for x in contract if isinstance(x, str)]
    if isinstance(contract, str) and contract.strip():
        return [contract.strip()]
    return ["result", "evidence"]


def build_result_skeleton(case_id, contract_fields, status, init_report):
    res = {
        "case_id": case_id,
        "status": status,
        "result": [],
        "evidence": [],
        "uncertainties": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": init_report.get("ts", now_ts()), "step": "init", "note": "骨架落盘"}],
        "errors": [],
        "runtime": {"started_at": init_report.get("ts", now_ts()), "notes": []},
    }
    for f in contract_fields:
        res.setdefault(f, None)
    if init_report.get("case_json_error"):
        res["errors"].append(init_report["case_json_error"])
    return res


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    """Step 0：读 case.json，落盘 result.json 骨架 + contract_meta + material_manifest。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    report = {"step": "init", "ts": now_ts()}

    case_obj, err = read_json_safe(os.path.join(input_dir, "case.json"))
    if err is not None:
        case_obj = None
        report["case_json_error"] = err

    case_id = None
    top_keys = []
    if isinstance(case_obj, dict):
        top_keys = [str(k) for k in case_obj.keys()]
        case_id = case_obj.get("id") or case_obj.get("case_id") or case_obj.get("caseId")
    if not case_id:
        case_id = infer_case_id(input_dir)

    contract = {}
    if isinstance(case_obj, dict):
        contract = case_obj.get("output_contract") or case_obj.get("outputContract") or {}
    contract_fields = normalize_contract(contract)

    materials = discover_materials(input_dir)
    manifest = {
        "case_id": case_id,
        "contract_fields": contract_fields,
        "case_top_keys": top_keys,
        "materials": materials,
    }
    write_json(os.path.join(work_dir, "contract_meta.json"), manifest)
    write_json(os.path.join(work_dir, "material_manifest.json"), {"files": materials})

    has_case_file = os.path.exists(os.path.join(input_dir, "case.json"))
    if case_obj is None and has_case_file:
        status = "input_error"
    elif case_obj is None and not materials:
        status = "insufficient_evidence"
    else:
        status = "partial"

    skeleton = build_result_skeleton(case_id, contract_fields, status, report)
    write_json(os.path.join(output_dir, "result.json"), skeleton)
    report["status"] = status
    report["case_id"] = case_id
    return report


# ---------------------------------------------------------------------------
# docx 解析
# ---------------------------------------------------------------------------

def parse_docx_text(path: str):
    """解析 docx 的 document.xml，返回段落列表。

    每段: {"text": 全段文本, "spans": [{"start","end","text","highlight"}]}
    高亮锚点由 run 的 <w:highlight> 给出；tab/br 归一为 \\t / \\n。
    """
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml")
    root = ET.fromstring(xml)
    body = root.find(_qn("body"))
    if body is None:
        body = root
    paragraphs = []
    for p in body.iter(_qn("p")):
        parts = []
        spans = []
        pos = 0
        for r in p.iter(_qn("r")):
            rtext = ""
            t_el = r.find(_qn("t"))
            if t_el is not None and t_el.text:
                rtext = t_el.text
            else:
                if r.find(_qn("tab")) is not None:
                    rtext = "\t"
                elif r.find(_qn("br")) is not None:
                    rtext = "\n"
            if not rtext:
                continue
            rpr = r.find(_qn("rPr"))
            hl = None
            if rpr is not None:
                h = rpr.find(_qn("highlight"))
                if h is not None:
                    hl = h.get("val") or h.get(_qn("val"))
            start = pos
            parts.append(rtext)
            end = start + len(rtext)
            if hl:
                spans.append({"start": start, "end": end, "text": rtext, "highlight": hl})
            pos = end
        paragraphs.append({"text": "".join(parts), "spans": spans})
    return paragraphs


_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;．])\s*")


def split_clauses(text: str):
    """粗分句：按中英文句末/分号切分，返回 (start, end, text) 列表。"""
    out = []
    pos = 0
    for m in _SENT_SPLIT.finditer(text):
        out.append((pos, m.end(), text[pos:m.end()]))
        pos = m.end()
    if pos < len(text):
        out.append((pos, len(text), text[pos:]))
    if not out:
        out = [(0, 0, "")]
    return out


def locate_anchor_in_text(text: str, start: int, end: int):
    """给定锚点在段内的字符区间，返回所在句/前句/后句与 clause 序号。"""
    clauses = split_clauses(text)
    idx = None
    for i, (s, e, _t) in enumerate(clauses):
        if start >= s and end <= e:
            idx = i
            break
    if idx is None:
        for i, (s, e, _t) in enumerate(clauses):
            if start < e and end > s:
                idx = i
                break
    if idx is None:
        idx = 0
    return {
        "clause": idx,
        "sentence": clauses[idx][2].strip(),
        "prev": clauses[idx - 1][2].strip() if idx > 0 else "",
        "next": clauses[idx + 1][2].strip() if idx + 1 < len(clauses) else "",
    }


# ---------------------------------------------------------------------------
# 候选清单发现
# ---------------------------------------------------------------------------

def _first_id(d):
    for k in ID_KEYS:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _scan_candidates(node, depth=0):
    """递归寻找“含 id 键的字典列表”，返回候选编号有序列表或 None。"""
    if depth > 6:
        return None
    if isinstance(node, list):
        ids = []
        for item in node:
            if isinstance(item, dict):
                v = _first_id(item)
                if v is not None:
                    ids.append(str(v))
        if ids and len(ids) == len(node) and len(set(ids)) == len(ids):
            return ids
        for item in node:
            r = _scan_candidates(item, depth + 1)
            if r:
                return r
        return None
    if isinstance(node, dict):
        for k in LIST_KEYS:
            if k in node:
                r = _scan_candidates(node[k], depth + 1)
                if r:
                    return r
        for v in node.values():
            r = _scan_candidates(v, depth + 1)
            if r:
                return r
    return None


def locate_candidate_ids(input_dir: str, default_count: int, case_id: str):
    """从 case.json/input.json/candidates.json 找候选编号；找不到则按高亮数量生成 C0X-n。"""
    for fn in ("case.json", "input.json", "candidates.json", "candidate_list.json"):
        p = os.path.join(input_dir, fn)
        if not os.path.exists(p):
            continue
        obj, err = read_json_safe(p)
        if err is not None or not isinstance(obj, dict):
            continue
        found = _scan_candidates(obj)
        if found:
            return found
    if default_count:
        return ["%s-%d" % (case_id, i + 1) for i in range(default_count)]
    return []


# ---------------------------------------------------------------------------
# IR 抽取
# ---------------------------------------------------------------------------

def build_candidates(anchors, paragraphs, candidate_ids, report):
    candidates = []
    for i, anchor in enumerate(anchors):
        cid = candidate_ids[i] if i < len(candidate_ids) else "CASE-%d" % (i + 1)
        para = paragraphs[anchor["paragraph"]]
        loc = locate_anchor_in_text(para["text"], anchor["start"], anchor["end"])
        candidates.append({
            "candidate_id": cid,
            "file": anchor["file"],
            "locator": {
                "paragraph": anchor["paragraph"] + 1,
                "clause": loc["clause"] + 1 if loc else None,
            },
            "locator_human": "第%d段第%d句" % (
                anchor["paragraph"] + 1,
                (loc["clause"] + 1) if loc else 1,
            ),
            "quote": anchor["quote"],
            "highlight": anchor["highlight"],
            "sentence": loc["sentence"] if loc else para["text"],
            "prev_sentence": loc["prev"] if loc else "",
            "next_sentence": loc["next"] if loc else "",
            "paragraph_text": para["text"],
        })
    if len(candidate_ids) != len(anchors):
        report["gaps"].append({
            "kind": "id_anchor_mismatch",
            "candidate_ids": len(candidate_ids),
            "anchors": len(anchors),
            "disposition": "编号与高亮锚点数量不一致，按文档顺序配对，需人工核对",
        })
    return candidates


def extract_ir(input_dir: str, work_dir: str, case_id=None):
    """Step 1：解析 docx，产出 case_ir.json（候选 + 锚点 + locator + 上下文）。"""
    os.makedirs(work_dir, exist_ok=True)
    report = {"step": "extract", "ts": now_ts(), "files": [], "anchors": 0, "gaps": []}
    if case_id is None:
        case_id = infer_case_id(input_dir)

    docx_files = [f for f in discover_materials(input_dir) if f["ext"] == ".docx"]
    other_docs = [f for f in discover_materials(input_dir)
                  if f["ext"] in (".doc",) and f["kind"] == "material"]

    all_paragraphs = []
    all_anchors = []
    for f in docx_files:
        try:
            paras = parse_docx_text(f["path"])
        except Exception as e:  # noqa: BLE001
            report["gaps"].append({"file": f["name"], "error": str(e), "disposition": "无法解析"})
            continue
        report["files"].append({"name": f["name"], "paragraphs": len(paras)})
        for pi, p in enumerate(paras):
            all_paragraphs.append({
                "file": f["name"],
                "index": len(all_paragraphs),
                "local_index": pi,
                "text": p["text"],
            })
            for sp in p["spans"]:
                if sp.get("highlight"):
                    all_anchors.append({
                        "file": f["name"],
                        "paragraph": len(all_paragraphs) - 1,
                        "start": sp["start"],
                        "end": sp["end"],
                        "quote": sp["text"],
                        "highlight": sp["highlight"],
                    })
    for f in other_docs:
        report["gaps"].append({"file": f["name"], "error": ".doc 需先转 .docx", "disposition": "无法解析"})

    candidate_ids = locate_candidate_ids(input_dir, len(all_anchors), case_id)
    candidates = build_candidates(all_anchors, all_paragraphs, candidate_ids, report)

    ir = {
        "case_id": case_id,
        "docx_files": report["files"],
        "paragraphs": all_paragraphs,
        "candidates": candidates,
        "gaps": report["gaps"],
        "anchor_count": len(all_anchors),
        "candidate_count": len(candidates),
    }
    write_json(os.path.join(work_dir, "case_ir.json"), ir)
    report["anchors"] = len(all_anchors)
    report["candidate_count"] = len(candidates)
    report["case_id"] = case_id
    return report


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------

def normalize_verdict(v):
    if not isinstance(v, str):
        return None, False
    key = v.strip().lower()
    if key in VERDICT_ALIASES:
        return VERDICT_ALIASES[key], True
    return None, False


def _norm_ws(s):
    return re.sub(r"\s+", "", s or "")


def quote_in_material(ir, quote):
    q = _norm_ws(quote)
    if not q:
        return False
    haystacks = []
    for p in ir.get("paragraphs", []) if isinstance(ir, dict) else []:
        haystacks.append(p.get("text", ""))
    for c in ir.get("candidates", []) if isinstance(ir, dict) else []:
        haystacks.append(c.get("sentence", ""))
        haystacks.append(c.get("paragraph_text", ""))
    for h in haystacks:
        if q in _norm_ws(h):
            return True
    return False


REQUIRED_ITEM_FIELDS = ("expression_features", "context_function", "handling_direction")


def validate_result(result_path: str, ir_path, work_dir: str):
    """Step 3：校验 case_id、二元覆盖、六要素、quote 可回溯与不越界。"""
    os.makedirs(work_dir, exist_ok=True)
    report = {"step": "validate", "ts": now_ts(), "checks": {}, "errors": [], "gaps": []}
    res, err = read_json_safe(result_path)
    if err is not None or not isinstance(res, dict):
        report["errors"].append("result.json 不可读或非对象: %s" % (err or ""))
        write_json(os.path.join(work_dir, "validation_report.json"), report)
        return report

    ir = None
    if ir_path and os.path.exists(ir_path):
        ir, _ = read_json_safe(ir_path)

    cid = res.get("case_id")
    report["checks"]["case_id"] = bool(cid and str(cid).strip())

    result = res.get("result")
    if not isinstance(result, list):
        report["errors"].append("result 字段缺失或非数组")
        result = []

    binary_errors, field_missing, evidence_missing, quote_mismatch = [], [], [], []
    seen_ids = []
    for item in result:
        if not isinstance(item, dict):
            binary_errors.append("非对象条目")
            continue
        item_id = item.get("candidate_id") or item.get("candidateId") or item.get("id")
        if item_id in (None, ""):
            field_missing.append("candidate_id 缺失")
            continue
        seen_ids.append(str(item_id))
        _v, ok = normalize_verdict(item.get("verdict"))
        if not ok:
            binary_errors.append("%s: 非法结论 %r" % (item_id, item.get("verdict")))
        for f in REQUIRED_ITEM_FIELDS:
            v = item.get(f)
            if v is None or (isinstance(v, str) and not v.strip()):
                field_missing.append("%s.%s" % (item_id, f))
        ev = item.get("evidence")
        if not isinstance(ev, dict) or not (ev.get("quote") and ev.get("locator")):
            evidence_missing.append(str(item_id))
        else:
            q = str(ev.get("quote", "")).strip()
            if q and ir and not quote_in_material(ir, q):
                quote_mismatch.append("%s: quote 未在材料原文找到" % item_id)

    result_ids = seen_ids
    ir_ids = []
    if ir and isinstance(ir.get("candidates"), list):
        ir_ids = [str(c.get("candidate_id")) for c in ir["candidates"] if c.get("candidate_id")]
    missing = [x for x in ir_ids if x not in result_ids]
    extra = [x for x in result_ids if x not in ir_ids]

    report["checks"]["binary"] = not binary_errors
    report["checks"]["fields_complete"] = not field_missing
    report["checks"]["evidence_traceable"] = not evidence_missing and not quote_mismatch
    report["checks"]["coverage_complete"] = bool(ir_ids) and not missing and not extra
    report["checks"]["no_scope_expansion"] = not extra
    report["coverage"] = {"ir_ids": ir_ids, "result_ids": result_ids, "missing": missing, "extra": extra}

    for e in binary_errors:
        report["errors"].append(e)
    for e in field_missing:
        report["gaps"].append(e)
    for e in evidence_missing:
        report["gaps"].append(e)
    for e in quote_mismatch:
        report["errors"].append(e)

    write_json(os.path.join(work_dir, "validation_report.json"), report)
    return report


def merge_reports(result_path: str, work_dir: str):
    """Step 4：合并校验报告，回填 sources/uncertainty，提升状态并留痕。"""
    report = {"step": "merge", "ts": now_ts()}
    res, err = read_json_safe(result_path)
    if err is not None or not isinstance(res, dict):
        res = {
            "case_id": infer_case_id(os.path.dirname(os.path.abspath(result_path)) or "."),
            "status": "input_error",
            "errors": [str(err)],
        }

    vr = None
    vr_path = os.path.join(work_dir, "validation_report.json")
    if os.path.exists(vr_path):
        vr, _ = read_json_safe(vr_path)

    checks = (vr or {}).get("checks", {}) if isinstance(vr, dict) else {}
    if vr is None:
        new_status = res.get("status", "partial")
    else:
        complete = all([
            checks.get("case_id", False),
            checks.get("binary", False),
            checks.get("fields_complete", False),
            checks.get("evidence_traceable", False),
            checks.get("coverage_complete", False),
        ])
        if complete and isinstance(res.get("result"), list) and res.get("result"):
            new_status = "complete"
        elif res.get("status") in ("insufficient_evidence", "input_error", "failed"):
            new_status = res["status"]
        else:
            new_status = "partial"
    res["status"] = new_status

    mm_path = os.path.join(work_dir, "material_manifest.json")
    if os.path.exists(mm_path):
        mm, _ = read_json_safe(mm_path)
        res.setdefault("sources", [])
        if isinstance(mm, dict) and isinstance(mm.get("files"), list):
            existing = {s.get("path") if isinstance(s, dict) else s for s in res["sources"]}
            for f in mm["files"]:
                if f.get("path") not in existing:
                    res["sources"].append(f)

    if vr and isinstance(vr, dict):
        unc = res.setdefault("uncertainties", [])
        unc_set = {str(x) for x in unc}
        for g in vr.get("gaps", []):
            s = str(g)
            if s not in unc_set:
                unc.append(g)
        for e in vr.get("errors", []):
            res.setdefault("errors", [])
            if e not in res["errors"]:
                res["errors"].append(e)

    cl = res.setdefault("change_log", [])
    cl.append({"ts": report["ts"], "step": "merge", "note": "状态提升为 %s" % new_status})
    rt = res.setdefault("runtime", {})
    rt["merged_at"] = report["ts"]

    write_json(result_path, res)
    report["status"] = new_status
    return report


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------

def make_synthetic_docx(tmp_dir: str) -> str:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="%s">'
        '<w:body>'
        '<w:p><w:r><w:t>正常文本句。</w:t></w:r></w:p>'
        '<w:p><w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr>'
        '<w:t>这是候选锚点。</w:t></w:r><w:r><w:t>后续文本。</w:t></w:r></w:p>'
        '</w:body></w:document>'
    ) % W_NS
    path = os.path.join(tmp_dir, "synthetic.docx")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", xml)
    return path


def selfcheck():
    """最小夹具自检：空目录、坏 JSON、最小 case.json、docx 解析、二元归一。"""
    tmp = tempfile.mkdtemp(prefix="skill_selfcheck_")
    results = []
    try:
        # 1. 空输入目录
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        bootstrap_result(empty_in, os.path.join(tmp, "o1"), os.path.join(tmp, "w1"))
        r1, _ = read_json_safe(os.path.join(tmp, "o1", "result.json"))
        ok1 = bool(r1 and isinstance(r1, dict) and r1.get("status") == "insufficient_evidence" and r1.get("case_id"))
        results.append(("empty_input", ok1))

        # 2. 坏 JSON
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json ")
        bootstrap_result(bad_in, os.path.join(tmp, "o2"), os.path.join(tmp, "w2"))
        r2, _ = read_json_safe(os.path.join(tmp, "o2", "result.json"))
        ok2 = bool(r2 and isinstance(r2, dict) and r2.get("status") == "input_error")
        results.append(("bad_json", ok2))

        # 3. 最小 case.json
        min_in = os.path.join(tmp, "min_in")
        os.makedirs(min_in)
        write_json(os.path.join(min_in, "case.json"), {
            "id": "C01",
            "output_contract": {"result": "list", "evidence": "list"},
        })
        bootstrap_result(min_in, os.path.join(tmp, "o3"), os.path.join(tmp, "w3"))
        r3, _ = read_json_safe(os.path.join(tmp, "o3", "result.json"))
        ok3 = bool(r3 and r3.get("case_id") == "C01" and r3.get("status") == "partial"
                   and "result" in r3 and "evidence" in r3)
        results.append(("minimal_case", ok3))

        # 4. docx 解析
        docx = make_synthetic_docx(tmp)
        paras = parse_docx_text(docx)
        n_hl = sum(len(p["spans"]) for p in paras)
        ok4 = bool(paras and n_hl == 1 and paras[1]["text"].startswith("这是候选锚点"))
        results.append(("docx_parse", ok4))

        # 5. 二元归一
        ok5 = (normalize_verdict("应保留") == (VERDICT_KEEP, True)
               and normalize_verdict("revise") == (VERDICT_REVISE, True)
               and normalize_verdict("maybe")[1] is False)
        results.append(("verdict_binary", ok5))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return {
        "ok": all(v for _, v in results),
        "checks": [{"name": n, "ok": ok} for n, ok in results],
    }
