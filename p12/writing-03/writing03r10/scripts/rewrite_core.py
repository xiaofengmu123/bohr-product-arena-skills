#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rewrite_core.py — 保真改写 Skill 的共享实现（纯标准库）。

设计要点（与“整文生成”类 Skill 的架构区别）：
1. 只读 Word（zipfile + xml.etree），把编号段 E0X 与黄色高亮 span 提取为“编辑目标”，
   未编号段落作为只读上下文，不进入改写范围。
2. 中间表示 = 段索引（segment_index.json）：每段含 diagnosis / epistemic_status /
   protected_elements（六维保护元素，每条带 locator + 逐字 quote + verdict）。
3. 替换稿与证据分离：rewrites.md 保持干净可粘贴，fidelity_map.json 承载全部溯源，
   避免把核对标记写进正文影响 R4 的“可直接粘贴”。
4. 校验顺序：先 evidence（逐条元素溯源）再 check（段齐全/编号/占位/引用），最后 merge。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

SEGMENT_RE = re.compile(r"\bE0([1-9])\b")
ALLOWED_CATEGORIES = {"fact", "term", "method", "cite", "scope", "strength"}
ALLOWED_STATUSES = {"observed", "interpreted", "planned", "exemplified", "explained", "concluded", "mixed"}
ALLOWED_VERDICTS = {"preserved", "adjusted", "removed", "risk", "pending_review"}

# 收口前必须清除的占位/缺项标记（出现即阻止 status=complete）
PLACEHOLDER_PATTERNS = [
    re.compile(r"待填写"),
    re.compile(r"PLACEHOLDER", re.I),
    re.compile(r"\bTODO\b", re.I),
    re.compile(r"\[缺失\]"),
    re.compile(r"\[待确认\]"),
    re.compile(r"\[待核\]"),
]
# 需要计入 uncertainties 的缺项/冲突标记
MISSING_MARKERS = ["[缺失]", "[待确认]", "[待核]", "[冲突待确认]", "[无法解析]"]

CORE_KEYS = {
    "case_id", "result", "evidence", "status", "uncertainties", "sources",
    "pending_human", "change_log", "errors", "runtime", "deliverable", "fidelity_map",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json_file(path):
    """返回 (obj, err)。容错 utf-8-sig 与坏 JSON。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def load_json(path, default):
    obj, _err = read_json_file(path)
    return default if obj is None else obj


def write_json(path, obj):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def _empty_like(v):
    if isinstance(v, (list, tuple)):
        return []
    if isinstance(v, dict):
        return {}
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return None  # 数值型契约缺值给 null，避免伪造
    return None


def find_case_file(input_dir):
    exact = os.path.join(input_dir, "case.json")
    if os.path.isfile(exact):
        return exact
    for root, _dirs, files in os.walk(input_dir):
        for f in files:
            if f.lower() == "case.json":
                return os.path.join(root, f)
    for root, _dirs, files in os.walk(input_dir):
        for f in files:
            if f.lower().startswith("case") and f.lower().endswith(".json"):
                return os.path.join(root, f)
    return None


def find_docx(input_dir):
    out = []
    for root, _dirs, files in os.walk(input_dir):
        for f in files:
            if f.lower().endswith(".docx"):
                out.append(os.path.join(root, f))
    return out


def _pick_docx(paths, case_id):
    if not paths:
        return None
    key = (case_id or "").lower()
    for p in paths:
        if key and key in os.path.basename(p).lower():
            return p
    return paths[0]


def _sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:  # noqa: BLE001
        return None


def _walk_strings(obj):
    """递归产出 case.json 中的全部字符串，用于发现材料路径或内嵌 base64。"""
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _walk_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_strings(v)
    elif isinstance(obj, str):
        yield obj


def _looks_like_b64_docx(s):
    """判断字符串是否为 base64 编码的 docx（zip 魔数 PK 开头）。"""
    if not isinstance(s, str):
        return False
    s = re.sub(r"\s+", "", s)
    if not s.startswith("UEsDB"):
        return False
    try:
        raw = base64.b64decode(s)
    except Exception:  # noqa: BLE001
        return False
    return raw[:2] == b"PK"


def _find_embedded_docx(case, input_dir, work_dir):
    """从 case.json 里找 docx：先找路径字段，再找 base64 内嵌。"""
    for s in _walk_strings(case):
        if s.endswith(".docx"):
            if os.path.isfile(s):
                return s
            cand = os.path.join(input_dir, s)
            if os.path.isfile(cand):
                return cand
    for s in _walk_strings(case):
        if _looks_like_b64_docx(s):
            raw = base64.b64decode(re.sub(r"\s+", "", s))
            path = os.path.join(work_dir, "material.docx")
            with open(path, "wb") as f:
                f.write(raw)
            return path
    return None


def _run_text(r):
    """按文档顺序抽取 run 内文本，t/tab/br 分别处理。"""
    parts = []
    for node in r.iter():
        tag = node.tag
        if tag == W_NS + "t":
            parts.append(node.text or "")
        elif tag == W_NS + "tab":
            parts.append("\t")
        elif tag in (W_NS + "br", W_NS + "cr"):
            parts.append("\n")
    return "".join(parts)


def read_docx(path):
    """解析 .docx 主文档，返回 (paragraphs, errors)。段落含黄色高亮 span。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            doc_name = "word/document.xml"
            if doc_name not in names:
                cand = [n for n in names
                        if n.startswith("word/") and n.endswith(".xml") and "document" in n.lower()]
                if not cand:
                    return None, ["word/document.xml not found in archive"]
                doc_name = cand[0]
            data = z.read(doc_name)
    except Exception as e:  # noqa: BLE001
        return None, ["cannot open docx: %s" % e]

    try:
        root = ET.fromstring(data)
    except Exception as e:  # noqa: BLE001
        return None, ["cannot parse document.xml: %s" % e]

    body = root.find(W_NS + "body")
    if body is None:
        return None, ["body element not found"]

    paragraphs = []
    idx = 0
    for p in body.iter(W_NS + "p"):
        texts = []
        highlights = []
        for r in p.iter(W_NS + "r"):
            t = _run_text(r)
            rpr = r.find(W_NS + "rPr")
            hl = None
            if rpr is not None:
                h = rpr.find(W_NS + "highlight")
                if h is not None:
                    hl = h.get(W_NS + "val") or h.get("val") or "highlight"
            if t:
                texts.append(t)
                if hl:
                    highlights.append((hl, t))
        text = "".join(texts)
        paragraphs.append({
            "index": idx,
            "text": text,
            "highlight": highlights,
            "has_yellow": any((c or "").lower() == "yellow" for c, _t in highlights),
        })
        idx += 1
    return paragraphs, []


def locate_segments(paragraphs):
    segs = []
    seen = set()
    for p in paragraphs:
        m = SEGMENT_RE.search(p["text"])
        if m:
            sid = "E0" + m.group(1)
            if sid in seen:
                continue
            seen.add(sid)
            segs.append({
                "segment_id": sid,
                "para_index": p["index"],
                "quote": p["text"],
                "highlighted_spans": [t for c, t in p["highlight"] if (c or "").lower() == "yellow"],
                "has_yellow": p["has_yellow"],
                "locator": "document.xml#p%d" % p["index"],
            })
    segs.sort(key=lambda s: int(s["segment_id"][2:]))
    return segs


def bootstrap(input_dir, output_dir, work_dir):
    """Step 0：落盘 result.json 骨架 + segment_index.json。"""
    for d in (output_dir, work_dir):
        os.makedirs(d, exist_ok=True)
    t0 = time.time()
    change_log = [{"ts": now_iso(), "step": "init", "note": "bootstrap result skeleton + segment index"}]
    errors = []
    status = "partial"

    case_path = find_case_file(input_dir)
    case = {}
    case_id = None
    if case_path:
        case, case_err = read_json_file(case_path)
        if case is None:
            errors.append("case.json parse error: %s" % case_err)
            status = "input_error"
            case = {}
        else:
            case_id = case.get("id") or case.get("case_id") or None
    else:
        errors.append("case.json not found in %s" % input_dir)

    if case_id is None:
        case_id = os.path.basename((case_path or input_dir).rstrip("/\\")) or "unknown"

    contract = case.get("output_contract") if isinstance(case, dict) else None
    extra = {}
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in CORE_KEYS:
                extra[k] = _empty_like(v)

    docx_paths = find_docx(input_dir)
    chosen = _pick_docx(docx_paths, case_id)
    if not chosen:
        chosen = _find_embedded_docx(case, input_dir, work_dir)
    paragraphs = []
    segments = []
    if chosen:
        paragraphs, perr = read_docx(chosen)
        if paragraphs is None:
            errors.append("docx parse failed: %s" % "; ".join(perr))
            paragraphs = []
        else:
            segments = locate_segments(paragraphs)
            if not segments:
                errors.append("no numbered segments (E01..E08/E09) detected in %s" % chosen)
    else:
        errors.append("no .docx found under %s" % input_dir)
        if status == "partial":
            status = "insufficient_evidence"

    segment_index = {
        "case_id": case_id,
        "docx": chosen,
        "source_sha256": _sha256_file(chosen) if chosen and os.path.isfile(chosen) else None,
        "paragraphs": [
            {"index": p["index"], "text": p["text"], "has_yellow": p["has_yellow"],
             "highlight": p["highlight"]}
            for p in paragraphs
        ],
        "segments": [
            {
                "segment_id": s["segment_id"],
                "para_index": s["para_index"],
                "locator": s["locator"],
                "quote": s["quote"],
                "highlighted_spans": s["highlighted_spans"],
                "has_yellow": s["has_yellow"],
                "diagnosis": None,
                "epistemic_status": None,
                "protected_elements": [],
                "replacement": None,
                "kept_reason": None,
                "removed_notes": [],
            }
            for s in segments
        ],
    }
    write_json(os.path.join(work_dir, "segment_index.json"), segment_index)
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case_id,
        "case_path": case_path,
        "docx": chosen,
        "paragraph_count": len(paragraphs),
        "segment_count": len(segments),
        "contract_keys": sorted(extra.keys()),
    })

    result = {
        "case_id": case_id,
        "result": None,
        "evidence": [],
        "status": status,
        "uncertainties": [],
        "sources": [],
        "pending_human": [],
        "change_log": change_log,
        "errors": errors,
        "runtime": {"started_at": now_iso(), "seconds": round(time.time() - t0, 2)},
        "deliverable": "rewrites.md",
        "fidelity_map": "fidelity_map.json",
    }
    result.update(extra)
    write_json(os.path.join(output_dir, "result.json"), result)
    return result


def validate_evidence(draft_path, index_path, work_dir):
    """Step 3a：逐条校验六维保护元素（locator + 逐字 quote + verdict + 改写落点）。"""
    os.makedirs(work_dir, exist_ok=True)
    index = load_json(index_path, None)
    if index is None:
        rep = {"ok": False, "errors": ["segment_index.json not readable"], "warnings": []}
        write_json(os.path.join(work_dir, "evidence_report.json"), rep)
        return rep

    draft_text = ""
    if draft_path and os.path.isfile(draft_path):
        try:
            with open(draft_path, "r", encoding="utf-8-sig") as f:
                draft_text = f.read()
        except Exception as e:  # noqa: BLE001
            rep = {"ok": False, "errors": ["draft not readable: %s" % e], "warnings": []}
            write_json(os.path.join(work_dir, "evidence_report.json"), rep)
            return rep

    errors = []
    warnings = []
    details = []
    seen_ids = set()

    for seg in index.get("segments") or []:
        sid = seg.get("segment_id")
        seg_text = seg.get("quote") or ""
        replacement = seg.get("replacement")
        elements = seg.get("protected_elements") or []
        seg_problems = []

        if not elements:
            warnings.append("%s: no protected_elements（若为纯删冗余段，请在 diagnosis.note 说明）" % sid)

        for el in elements:
            eid = el.get("id") or ("%s-?" % sid)
            if eid in seen_ids:
                errors.append("duplicate element id: %s" % eid)
            seen_ids.add(eid)

            cat = el.get("category")
            if cat not in ALLOWED_CATEGORIES:
                seg_problems.append("%s: bad category %r" % (eid, cat))

            oq = el.get("original_quote")
            if not isinstance(oq, str) or not oq.strip():
                seg_problems.append("%s: missing original_quote" % eid)
            elif oq not in seg_text:
                seg_problems.append("%s: original_quote not verbatim in source paragraph" % eid)

            if not el.get("locator"):
                seg_problems.append("%s: missing locator" % eid)

            verdict = el.get("verdict")
            if verdict not in ALLOWED_VERDICTS:
                seg_problems.append("%s: bad verdict %r" % (eid, verdict))

            rq = el.get("rewritten_quote")
            if verdict in ("preserved", "adjusted"):
                if not isinstance(rq, str) or not rq.strip():
                    seg_problems.append("%s: verdict=%s but missing rewritten_quote" % (eid, verdict))
                elif replacement is None:
                    seg_problems.append("%s: segment replacement not filled" % eid)
                elif rq != oq and rq not in replacement:
                    seg_problems.append("%s: rewritten_quote not found in replacement" % eid)
            elif verdict == "removed":
                removed_notes = seg.get("removed_notes") or []
                has_note = el.get("note") or any(eid in n for n in removed_notes if isinstance(n, str))
                if not has_note:
                    seg_problems.append("%s: verdict=removed but no removal justification" % eid)
            elif verdict in ("risk", "pending_review"):
                warnings.append("%s: verdict=%s -> 进 uncertainties/pending_human" % (eid, verdict))

        if seg.get("diagnosis") is None:
            warnings.append("%s: diagnosis missing" % sid)
        if seg.get("epistemic_status") not in ALLOWED_STATUSES:
            warnings.append("%s: epistemic_status missing/invalid" % sid)
        if replacement is None:
            if not seg.get("kept_reason"):
                warnings.append("%s: replacement missing（仅 kept_reason 说明时允许）" % sid)
        elif seg.get("kept_reason") and replacement != seg_text:
            warnings.append("%s: kept_reason set but replacement differs from original" % sid)

        details.append({"segment_id": sid, "problems": seg_problems})
        errors.extend(seg_problems)

    rep = {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "segments": details,
        "protected_element_count": len(seen_ids),
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), rep)
    return rep


def check_consistency(draft_path, index_path, work_dir, result_path=None):
    """Step 3b：段齐全/编号连续/占位符/result.json 契约检查。"""
    os.makedirs(work_dir, exist_ok=True)
    errors = []
    warnings = []
    index = load_json(index_path, None)
    if index is None:
        rep = {"ok": False, "errors": ["segment_index.json not readable"], "warnings": []}
        write_json(os.path.join(work_dir, "check_report.json"), rep)
        return rep

    segments = index.get("segments") or []
    expected = [s.get("segment_id") for s in segments]

    draft_text = ""
    if not draft_path or not os.path.isfile(draft_path):
        errors.append("rewrites.md not found at %s" % (draft_path or "?"))
    else:
        try:
            with open(draft_path, "r", encoding="utf-8-sig") as f:
                draft_text = f.read()
        except Exception as e:  # noqa: BLE001
            errors.append("rewrites.md not readable: %s" % e)

    if not expected:
        errors.append("no expected segments in index")
    for sid in expected:
        if sid not in draft_text:
            errors.append("%s missing in rewrites.md" % sid)

    for pat in PLACEHOLDER_PATTERNS:
        if pat.search(draft_text):
            errors.append("占位符/缺项标记残留 in draft: %s" % pat.pattern)

    nums = sorted(int(s[2:]) for s in expected if re.fullmatch(r"E0[1-9]", s))
    if nums and nums != list(range(min(nums), max(nums) + 1)):
        warnings.append("segment numbering not continuous: %s" % nums)

    index_blob = json.dumps(segments, ensure_ascii=False)
    marker_hits = [m for m in MISSING_MARKERS if m in draft_text or m in index_blob]

    result = None
    if result_path and os.path.isfile(result_path):
        result, rerr = read_json_file(result_path)
        if result is None:
            errors.append("result.json not valid JSON: %s" % rerr)
    if result is not None:
        for key in ("case_id", "result", "evidence", "status", "uncertainties"):
            if key not in result:
                errors.append("result.json missing key %s" % key)
        if marker_hits and not (result.get("uncertainties") or []):
            warnings.append("缺项标记 %s 存在但 uncertainties 为空" % marker_hits)
        if result.get("status") == "complete" and (marker_hits or not draft_text):
            warnings.append("status=complete 但仍有缺项标记/空稿")

    rep = {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "expected_segments": expected,
        "missing_markers": marker_hits,
    }
    write_json(os.path.join(work_dir, "check_report.json"), rep)
    return rep


def merge_reports(result_path, work_dir):
    """Step 4：回填 result.json，生成 fidelity_map.json，诚实升级 status。"""
    result = load_json(result_path, None)
    if result is None:
        result = {"status": "failed", "errors": ["result.json unreadable"]}

    index = load_json(os.path.join(work_dir, "segment_index.json"), None)
    ev = load_json(os.path.join(work_dir, "evidence_report.json"), {})
    chk = load_json(os.path.join(work_dir, "check_report.json"), {})

    segments = (index or {}).get("segments") or []
    case_id = (index or {}).get("case_id") or result.get("case_id")

    sources = []
    evidence = []
    pending_human = []
    uncertainties = list(result.get("uncertainties") or [])
    for seg in segments:
        sid = seg.get("segment_id")
        elems = seg.get("protected_elements") or []
        sources.append({"id": sid, "segment_id": sid, "locator": seg.get("locator"),
                        "quote": seg.get("quote"), "kind": "segment"})
        evidence.append({
            "segment_id": sid,
            "locator": seg.get("locator"),
            "original_quote": seg.get("quote"),
            "replacement": seg.get("replacement"),
            "kept_reason": seg.get("kept_reason"),
            "epistemic_status": seg.get("epistemic_status"),
            "protected_element_ids": [e.get("id") for e in elems],
        })
        for e in elems:
            sources.append({
                "id": e.get("id"), "segment_id": sid, "category": e.get("category"),
                "locator": e.get("locator"), "quote": e.get("original_quote"),
            })
            if e.get("verdict") in ("risk", "pending_review"):
                pending_human.append({
                    "id": e.get("id"), "segment_id": sid, "category": e.get("category"),
                    "verdict": e.get("verdict"), "note": e.get("note") or "needs human review",
                })
            if e.get("verdict") == "removed":
                uncertainties.append({"segment_id": sid, "element_id": e.get("id"),
                                      "kind": "removed", "note": e.get("note") or "intentionally removed"})

    for w in (ev.get("warnings") or []):
        uncertainties.append({"kind": "evidence_warning", "note": w})
    for w in (chk.get("warnings") or []):
        uncertainties.append({"kind": "check_warning", "note": w})
    for err in (ev.get("errors") or []):
        uncertainties.append({"kind": "evidence_error", "note": err})
    for err in (chk.get("errors") or []):
        uncertainties.append({"kind": "check_error", "note": err})

    seg_map = {}
    checklist = []
    for seg in segments:
        sid = seg.get("segment_id")
        seg_map[sid] = {
            "replacement": seg.get("replacement"),
            "epistemic_status": seg.get("epistemic_status"),
            "kept_reason": seg.get("kept_reason"),
        }
        checklist.extend(seg.get("protected_elements") or [])

    result["case_id"] = case_id or result.get("case_id") or "unknown"
    result["result"] = {"deliverable": "rewrites.md", "segments": seg_map,
                        "fidelity_checklist": checklist}
    result["sources"] = sources
    result["evidence"] = evidence
    result["uncertainties"] = uncertainties
    result["pending_human"] = pending_human

    out_dir = os.path.dirname(os.path.abspath(result_path)) or "."
    deliverable_exists = os.path.isfile(os.path.join(out_dir, "rewrites.md"))
    ev_ok = bool(ev.get("ok"))
    chk_ok = bool(chk.get("ok"))
    if not segments:
        new_status = "insufficient_evidence"
    elif ev_ok and chk_ok and deliverable_exists and seg_map and all(s.get("replacement") for s in segments):
        new_status = "complete"
    else:
        new_status = "partial"
    if result.get("status") == "input_error":
        new_status = "input_error"

    result["status"] = new_status
    result["errors"] = list(result.get("errors") or [])
    result["change_log"] = list(result.get("change_log") or [])
    result["change_log"].append({
        "ts": now_iso(), "step": "merge",
        "note": "status=%s ev_ok=%s chk_ok=%s segments=%d deliverable=%s" % (
            new_status, ev_ok, chk_ok, len(segments), deliverable_exists),
    })
    result["runtime"] = result.get("runtime") or {}
    result["runtime"]["merged_at"] = now_iso()

    write_json(result_path, result)

    fid_map = {
        "case_id": result["case_id"],
        "segments": [
            {
                "segment_id": s.get("segment_id"),
                "locator": s.get("locator"),
                "original_quote": s.get("quote"),
                "diagnosis": s.get("diagnosis"),
                "epistemic_status": s.get("epistemic_status"),
                "replacement": s.get("replacement"),
                "kept_reason": s.get("kept_reason"),
                "highlighted_spans": s.get("highlighted_spans"),
                "protected_elements": s.get("protected_elements"),
            }
            for s in segments
        ],
    }
    write_json(os.path.join(out_dir, "fidelity_map.json"), fid_map)
    return result


def _build_mini_docx():
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        '<w:p><w:r><w:t>前言：未编号段落，不在编辑范围。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E01 本方案采用 </w:t></w:r>'
        '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>拟验证</w:t></w:r>'
        '<w:r><w:t> 的检测流程，验收值待冻结。</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def selfcheck():
    base = tempfile.mkdtemp(prefix="fidelity_rewrite_selftest_")
    results = {}

    # 1) 正常最小夹具全流程
    in_dir = os.path.join(base, "input")
    out_dir = os.path.join(base, "output")
    work_dir = os.path.join(base, "work")
    for d in (in_dir, out_dir, work_dir):
        os.makedirs(d)
    write_json(os.path.join(in_dir, "case.json"),
               {"id": "C99", "output_contract": {"extra_field": None}})
    with open(os.path.join(in_dir, "C99.docx"), "wb") as f:
        f.write(_build_mini_docx())

    r0 = bootstrap(in_dir, out_dir, work_dir)
    idx = load_json(os.path.join(work_dir, "segment_index.json"), None)
    results["bootstrap"] = {"status": r0["status"], "segments": len((idx or {}).get("segments", []))}

    seg = idx["segments"][0]
    seg["diagnosis"] = {"problem": "机械结构", "action": "保留具体命题，压缩冗余"}
    seg["epistemic_status"] = "planned"
    seg["protected_elements"] = [{
        "id": "E01-F1", "category": "strength", "original_quote": "拟验证",
        "locator": seg["locator"], "rewritten_quote": "拟验证", "verdict": "preserved",
    }]
    seg["replacement"] = seg["quote"]
    seg["kept_reason"] = "原文已清楚，原样保留"
    write_json(os.path.join(work_dir, "segment_index.json"), idx)

    draft_path = os.path.join(out_dir, "rewrites.md")
    with open(draft_path, "w", encoding="utf-8") as f:
        f.write("# 保真改写稿\n\n## E01\n%s\n" % seg["quote"])

    ev = validate_evidence(draft_path, os.path.join(work_dir, "segment_index.json"), work_dir)
    chk = check_consistency(draft_path, os.path.join(work_dir, "segment_index.json"),
                            work_dir, result_path=os.path.join(out_dir, "result.json"))
    merged = merge_reports(os.path.join(out_dir, "result.json"), work_dir)
    results["pipeline"] = {"ev_ok": ev["ok"], "chk_ok": chk["ok"],
                           "final_status": merged["status"]}
    assert merged["status"] == "complete", "expected complete, got %s" % merged["status"]
    assert os.path.isfile(os.path.join(out_dir, "fidelity_map.json"))

    # 2) 空目录 → insufficient_evidence
    empty = os.path.join(base, "empty")
    os.makedirs(empty)
    r_empty = bootstrap(empty, os.path.join(empty, "output"), os.path.join(empty, "work"))
    results["empty"] = r_empty["status"]
    assert r_empty["status"] == "insufficient_evidence"

    # 3) 坏 JSON → input_error
    bad = os.path.join(base, "bad")
    os.makedirs(bad)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ not valid json")
    r_bad = bootstrap(bad, os.path.join(bad, "output"), os.path.join(bad, "work"))
    results["bad_json"] = r_bad["status"]
    assert r_bad["status"] == "input_error"

    ok = all([
        results["bootstrap"]["segments"] >= 1,
        results["pipeline"]["ev_ok"],
        results["pipeline"]["chk_ok"],
        results["pipeline"]["final_status"] == "complete",
        results["empty"] == "insufficient_evidence",
        results["bad_json"] == "input_error",
    ])
    return {"ok": ok, "results": results, "case_id": r0["case_id"]}
