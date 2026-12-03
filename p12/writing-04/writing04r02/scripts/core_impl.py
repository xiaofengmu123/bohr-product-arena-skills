#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研写作“语境判别”Skill 的共享实现（纯 Python 标准库）。

本文件不生成科研结论。它只做确定性、可复核的工程动作：

  * 发现并解析 /input 下的 case.json / task.md / .docx；
  * 从 docx 中抽取黄色高亮（或黄色底纹）锚点及其上下文，形成候选索引；
  * 落盘 result.json 骨架（早落盘、可增量改进）；
  * 校验二元判定、覆盖率、逐字 quote 溯源、不越界不改写等硬约束；
  * 把校验报告合并回 result.json 并诚实计算完成状态。

判定本身（应修改 / 应保留及理由）由使用本 Skill 的模型完成，脚本只负责
“材料可定位、输出可复核、失败可解释”。全部函数无随机性、无网络依赖。
"""
from __future__ import annotations

import base64
import copy
import datetime
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from xml.etree import ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# 统一输出字段（任务契约）与 Skill 附加字段
TASK_FIELDS = ("case_id", "result", "evidence", "status", "uncertainties")
SKILL_FIELDS = ("sources", "uncertainty", "pending_human", "change_log",
                "errors", "degradations", "status_reason", "skill_version")

# status 词汇：任务原文“成功/部分完成/无法判断/失败及原因”
STATUS_VOCAB = ("success", "partial", "undeterminable", "failed")
STATUS_CN = {
    "success": "成功",
    "partial": "部分完成",
    "undeterminable": "无法判断",
    "failed": "失败",
}
# 二元判定词汇：仅二选一，不得出现第三种
VERDICTS = ("应修改", "应保留")

CANDIDATE_KEYS = (
    "candidates", "candidate_list", "candidates_list", "script_candidates",
    "anchors", "anchor_list", "highlights", "flagged", "suspected", "items",
)
CONFIG_KEYS = (
    "genre", "discipline", "author_edit_scope", "edit_scope",
    "lock_requirements", "locked", "context_notes", "design_notes",
    "term_notes", "notes", "instructions", "output_contract",
)
DOCX_KEYS = ("docx_path", "document_path", "manuscript_path", "word_path", "docx")
DOCX_B64_KEYS = ("docx_base64", "document_base64", "word_base64", "manuscript_base64")


def _q(tag: str) -> str:
    return "{%s}%s" % (W_NS, tag)


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def load_json(path):
    """容错读取 JSON；返回 (obj, err)。坏 JSON/坏编码不抛异常。"""
    if not path or not os.path.isfile(path):
        return None, "missing file: %s" % (path,)
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return json.load(fh), None
    except Exception as exc:  # noqa: BLE001
        return None, "json load failed (%s): %s" % (path, exc)


def write_json(path: str, obj) -> None:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# 输入发现与解析
# --------------------------------------------------------------------------- #

def discover_files(input_dir: str):
    found = {"case": None, "task": None, "docx": [], "json": []}
    if not input_dir or not os.path.isdir(input_dir):
        return found
    for root, _dirs, files in os.walk(input_dir):
        for fn in files:
            lp = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json" and found["case"] is None:
                found["case"] = lp
            elif low == "task.md" and found["task"] is None:
                found["task"] = lp
            elif low.endswith(".docx"):
                found["docx"].append(lp)
            elif low.endswith(".json"):
                found["json"].append(lp)
    return found


def _dig(obj, keys):
    if not isinstance(obj, dict):
        return None
    for k in keys:
        if k in obj and obj[k] is not None:
            return obj[k]
    return None


def normalize_candidates(raw):
    """把多种候选清单形态归一为 [{candidate_id, text}]。"""
    out = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                cid = (_dig(item, ("candidate_id", "candidateId", "id", "anchor_id",
                                   "anchorId", "no", "number", "key")))
                text = _dig(item, ("text", "quote", "content", "candidate", "expression"))
                if cid is None:
                    cid = None
                out.append({"candidate_id": cid if cid is not None else None,
                            "text": text if isinstance(text, str) else None})
            elif isinstance(item, str):
                out.append({"candidate_id": None, "text": item})
            else:
                out.append({"candidate_id": None, "text": None})
    elif isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                out.append({"candidate_id": k,
                            "text": _dig(v, ("text", "quote", "content", "candidate"))})
            else:
                out.append({"candidate_id": k,
                            "text": v if isinstance(v, str) else None})
    return out


def _decode_b64(s):
    if not isinstance(s, str) or not s.strip():
        return None
    s = s.strip()
    for attempt in (s, s.replace("\n", ""), s.replace("\r", "")):
        try:
            return base64.b64decode(attempt, validate=True)
        except Exception:  # noqa: BLE001
            continue
    return None


def _resolve_docx(case_obj, files, case_id):
    """返回 (docx_path, docx_bytes)。优先级：显式路径 > base64 > 目录扫描。"""
    docx_path, docx_bytes = None, None
    if isinstance(case_obj, dict):
        for k in DOCX_KEYS:
            v = case_obj.get(k)
            if isinstance(v, str) and v.strip():
                p = v.strip()
                if not os.path.isabs(p):
                    for base in (os.path.dirname(files.get("case") or ""), "."):
                        if base:
                            cand = os.path.join(base, p)
                            if os.path.isfile(cand):
                                p = cand
                                break
                if os.path.isfile(p):
                    docx_path = p
                    break
        if docx_path is None:
            for k in DOCX_B64_KEYS:
                b = _decode_b64(case_obj.get(k))
                if b is not None:
                    docx_bytes = b
                    break
        if docx_bytes is None and docx_path is None:
            doc = case_obj.get("document") or case_obj.get("materials")
            if isinstance(doc, dict):
                p = _dig(doc, ("path", "file", "docx_path"))
                if isinstance(p, str) and os.path.isfile(p):
                    docx_path = p
                else:
                    b = _decode_b64(_dig(doc, ("base64", "b64", "data", "content")))
                    if b is not None:
                        docx_bytes = b
            if docx_bytes is None and docx_path is None:
                mats = case_obj.get("materials")
                if isinstance(mats, list):
                    for m in mats:
                        if isinstance(m, dict):
                            b = _decode_b64(_dig(m, ("base64", "b64", "data")))
                            if b is not None:
                                docx_bytes = b
                                break
                            p = _dig(m, ("path", "file", "docx_path"))
                            if isinstance(p, str) and os.path.isfile(p):
                                docx_path = p
                                break
    if docx_bytes is None and docx_path is None and files.get("docx"):
        for p in files["docx"]:
            if case_id and case_id.lower() in os.path.basename(p).lower():
                docx_path = p
                break
        if docx_path is None:
            docx_path = files["docx"][0]
    if docx_bytes is None and docx_path is not None:
        try:
            with open(docx_path, "rb") as fh:
                docx_bytes = fh.read()
        except Exception:  # noqa: BLE001
            docx_bytes = None
    return docx_path, docx_bytes


def resolve_case_id(case_obj, files):
    if isinstance(case_obj, dict):
        cid = _dig(case_obj, ("case_id", "caseId", "id", "name"))
        if isinstance(cid, str) and cid.strip():
            return cid.strip()
    if files.get("case"):
        m = re.search(r"(C\d{2}|P\d{2}|case[-_]?\d+)", os.path.basename(files["case"]), re.I)
        if m:
            return m.group(1).upper()
    if files.get("docx"):
        m = re.search(r"(C\d{2}|P\d{2})", os.path.basename(files["docx"][0]), re.I)
        if m:
            return m.group(1).upper()
    return "unknown"


# --------------------------------------------------------------------------- #
# docx 解析：正文 + 高亮锚点
# --------------------------------------------------------------------------- #

def _run_highlight(rPr):
    if rPr is None:
        return None
    h = rPr.find(_q("highlight"))
    if h is not None:
        return h.get(_q("val")) or "yellow"
    shd = rPr.find(_q("shd"))
    if shd is not None:
        fill = (shd.get(_q("fill")) or "").lower()
        if fill in ("ffff00", "ffff99", "ffffcc", "ffffe0", "yellow"):
            return "yellow"
    return None


def extract_paragraphs(docx_bytes):
    """解析 word/document.xml，返回 (paragraphs, err)。

    每个 paragraph = {index, text, highlights:[{start, end, highlight}]}。
    高亮 span 的 start/end 是相对整段 text 的字符偏移。
    """
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
            xml = zf.read("word/document.xml")
    except Exception as exc:  # noqa: BLE001
        return None, "docx 解包失败：%s" % exc
    try:
        root = ET.fromstring(xml)
    except Exception as exc:  # noqa: BLE001
        return None, "document.xml 解析失败：%s" % exc

    body = root.find(_q("body"))
    if body is None:
        body = root
    paragraphs = []
    for p in body.iter(_q("p")):
        tokens = []
        hl_spans = []
        cur_hl, cur_hl_start, text_pos = None, None, 0
        for node in p.iter():
            if node.tag == _q("r"):
                rPr = node.find(_q("rPr"))
                hl = _run_highlight(rPr)
                rtext = []
                for t in node.iter(_q("t")):
                    rtext.append(t.text or "")
                rtext = "".join(rtext)
                if hl != cur_hl:
                    if cur_hl is not None and cur_hl_start is not None:
                        hl_spans.append({"start": cur_hl_start, "end": text_pos,
                                         "highlight": cur_hl})
                    cur_hl = hl
                    cur_hl_start = text_pos
                if rtext:
                    tokens.append(("t", rtext))
                    text_pos += len(rtext)
            elif node.tag == _q("tab"):
                tokens.append(("t", "\t"))
                text_pos += 1
            elif node.tag in (_q("br"), _q("cr")):
                tokens.append(("t", "\n"))
                text_pos += 1
        if cur_hl is not None and cur_hl_start is not None:
            hl_spans.append({"start": cur_hl_start, "end": text_pos, "highlight": cur_hl})
        full_text = "".join(v for _k, v in tokens if _k == "t")
        paragraphs.append({"index": len(paragraphs), "text": full_text,
                           "highlights": hl_spans})
    return paragraphs, None


def _context(paragraphs, idx):
    prev = paragraphs[idx - 1]["text"] if idx > 0 else ""
    cur = paragraphs[idx]["text"]
    nxt = paragraphs[idx + 1]["text"] if idx + 1 < len(paragraphs) else ""
    return {"prev": prev.strip(), "current": cur.strip(), "next": nxt.strip()}


def extract_highlighted_spans(docx_bytes):
    paragraphs, err = extract_paragraphs(docx_bytes)
    if err:
        return None, err
    spans = []
    for p in paragraphs:
        for hs in p["highlights"]:
            if hs.get("highlight") is None:
                continue
            start, end = hs["start"], hs["end"]
            spans.append({
                "para_index": p["index"],
                "text": p["text"][start:end],
                "highlight": hs["highlight"],
                "paragraph": p["text"],
                "context": _context(paragraphs, p["index"]),
            })
    return spans, None


def _norm(s):
    if s is None:
        return ""
    return re.sub(r"\s+", "", str(s))


def _text_match(a, b):
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    return na == nb or na in nb or nb in na


def build_candidate_index(case_id, candidates, spans):
    """把候选清单与高亮锚点对齐，返回 candidate 索引列表。"""
    items = []
    used = set()
    for cand in candidates:
        item = {
            "candidate_id": cand.get("candidate_id"),
            "text": cand.get("text"),
            "quote": None,
            "locator": None,
            "highlight": None,
            "paragraph": None,
            "context": None,
            "match": "none",
        }
        if cand.get("text") and spans:
            for si, sp in enumerate(spans):
                if si in used:
                    continue
                if _text_match(cand["text"], sp["text"]):
                    item.update({
                        "quote": sp["text"],
                        "locator": "docx 段落 %d（%s 高亮）" % (sp["para_index"] + 1, sp["highlight"]),
                        "highlight": sp["highlight"],
                        "paragraph": sp["paragraph"],
                        "context": sp["context"],
                        "match": "text",
                    })
                    used.add(si)
                    break
        items.append(item)

    remaining = [sp for si, sp in enumerate(spans) if si not in used]
    for item in items:
        if item["quote"] is None and remaining:
            sp = remaining.pop(0)
            item.update({
                "quote": sp["text"],
                "locator": "docx 段落 %d（%s 高亮）" % (sp["para_index"] + 1, sp["highlight"]),
                "highlight": sp["highlight"],
                "paragraph": sp["paragraph"],
                "context": sp["context"],
                "match": "order",
            })

    for i, item in enumerate(items):
        if not item.get("candidate_id"):
            item["candidate_id"] = "%s-%d" % (case_id, i + 1)
    return items


# --------------------------------------------------------------------------- #
# init：早落盘骨架
# --------------------------------------------------------------------------- #

def bootstrap_result(input_dir, output_dir, work_dir):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    files = discover_files(input_dir)
    case_obj = None
    case_err = None
    if files["case"]:
        case_obj, case_err = load_json(files["case"])
    if not isinstance(case_obj, dict):
        case_obj = {}

    case_id = resolve_case_id(case_obj, files)
    raw_candidates = _dig(case_obj, CANDIDATE_KEYS)
    candidates = normalize_candidates(raw_candidates)
    docx_path, docx_bytes = _resolve_docx(case_obj, files, case_id)

    spans, spans_err = None, None
    if docx_bytes:
        spans, spans_err = extract_highlighted_spans(docx_bytes)

    index_items = build_candidate_index(case_id, candidates, spans or [])

    degradations = []
    if case_err:
        degradations.append({"type": "case_json_error", "detail": case_err})
    if spans_err:
        degradations.append({"type": "docx_parse_error", "detail": spans_err})
    if docx_bytes and spans is not None and not spans:
        degradations.append({
            "type": "no_highlight_found",
            "detail": "docx 已解析但未发现黄色高亮/黄色底纹锚点；已按候选清单顺序回退",
        })
    if not docx_bytes:
        degradations.append({
            "type": "no_docx",
            "detail": "未取得 Word 原稿；仅依据 case.json 候选清单文本，locator 记为 unknown",
        })

    # 状态骨架（诚实）：早落盘 partial，随后增量提升
    if not files["case"] and not files["docx"]:
        status, reason = "failed", "输入为空：未发现 case.json/task.md/docx"
    elif not index_items:
        status, reason = "failed", "未发现任何候选（无候选清单且无高亮锚点）"
    elif not spans and not any(c.get("text") for c in candidates):
        status, reason = "undeterminable", "无 docx 高亮且无候选文本，无法定位候选原文"
    else:
        status, reason = "partial", "骨架已落盘，判定待填"

    result = {
        "case_id": case_id,
        "result": [],
        "evidence": [],
        "status": status,
        "status_reason": reason,
        "uncertainties": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "step": "init", "note": reason}],
        "errors": [],
        "degradations": degradations,
        "skill_version": "2.0.0",
    }

    for it in index_items:
        stub = {
            "candidate_id": it["candidate_id"],
            "verdict": None,
            "expression_features": "",
            "contextual_function": "",
            "evidence": {
                "locator": it.get("locator") or "unknown",
                "quote": it.get("quote") or "",
                "context": it.get("context") or {},
            },
            "handling_direction": "",
        }
        result["result"].append(stub)
        result["evidence"].append({
            "candidate_id": it["candidate_id"],
            "locator": it.get("locator") or "unknown",
            "quote": it.get("quote") or "",
            "paragraph": it.get("paragraph") or "",
            "context": it.get("context") or {},
            "match": it.get("match") or "none",
        })
        result["sources"].append({
            "candidate_id": it["candidate_id"],
            "locator": it.get("locator") or "unknown",
            "quote": it.get("quote") or "",
        })

    # 原题 output_contract（若给出）原样回填，未知键不删不改名
    oc = case_obj.get("output_contract") if isinstance(case_obj, dict) else None
    if isinstance(oc, dict):
        for k, v in oc.items():
            if k not in result:
                result[k] = None if v is None else copy.deepcopy(v)

    index_doc = {
        "case_id": case_id,
        "generated_at": now_iso(),
        "candidate_count": len(index_items),
        "highlight_count": len(spans or []),
        "docx_path": docx_path,
        "docx_sha256": sha256_bytes(docx_bytes) if docx_bytes else None,
        "has_docx": bool(docx_bytes),
        "config": {},
        "candidates": index_items,
    }
    for k in CONFIG_KEYS:
        if isinstance(case_obj, dict) and k in case_obj and case_obj[k] is not None:
            index_doc["config"][k] = case_obj[k]

    write_json(os.path.join(work_dir, "material_index.json"), index_doc)
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case_id,
        "candidate_count": len(index_items),
        "highlight_count": len(spans or []),
        "has_docx": bool(docx_bytes),
        "docx_path": docx_path,
        "docx_sha256": sha256_bytes(docx_bytes) if docx_bytes else None,
        "status_vocab": list(STATUS_VOCAB),
        "verdict_vocab": list(VERDICTS),
        "status_cn": STATUS_CN,
    })
    write_json(os.path.join(output_dir, "result.json"), result)

    return {
        "case_id": case_id,
        "status": status,
        "status_reason": reason,
        "candidate_count": len(index_items),
        "highlight_count": len(spans or []),
        "has_docx": bool(docx_bytes),
        "docx_path": docx_path,
        "degradations": degradations,
        "files": {
            "result": os.path.join(output_dir, "result.json"),
            "index": os.path.join(work_dir, "material_index.json"),
            "meta": os.path.join(work_dir, "contract_meta.json"),
        },
    }


# --------------------------------------------------------------------------- #
# fill：把模型判定的 judgments 合并进 result.json
# --------------------------------------------------------------------------- #

def fill_result(result_path, judgments_path):
    result, err = load_json(result_path)
    if result is None or not isinstance(result, dict):
        return {"ok": False, "errors": ["result.json 不可读：%s" % err]}
    jobs, jerr = load_json(judgments_path)
    if jobs is None:
        return {"ok": False, "errors": ["judgments 不可读：%s" % jerr]}
    if isinstance(jobs, list):
        jlist = jobs
    elif isinstance(jobs, dict):
        jlist = jobs.get("judgments") or jobs.get("result") or jobs.get("items") or []
    else:
        jlist = []

    stubs = result.get("result", [])
    by_id = {}
    for s in stubs:
        by_id[s.get("candidate_id")] = s

    report = {"ok": True, "filled": 0, "errors": [], "warnings": []}
    seen = set()
    for j in jlist:
        if not isinstance(j, dict):
            report["errors"].append({"issue": "judgment 非对象", "value": j})
            report["ok"] = False
            continue
        cid = j.get("candidate_id") or j.get("id")
        if cid is None:
            report["errors"].append({"issue": "judgment 缺少 candidate_id", "value": j})
            report["ok"] = False
            continue
        if cid in seen:
            report["warnings"].append({"candidate_id": cid, "issue": "重复判定，后者覆盖前者"})
        seen.add(cid)
        if cid not in by_id:
            report["errors"].append({
                "candidate_id": cid,
                "issue": "候选超出输入范围（不得扩大候选）",
            })
            report["ok"] = False
            continue

        stub = by_id[cid]
        verdict = j.get("verdict")
        if verdict not in VERDICTS:
            report["errors"].append({
                "candidate_id": cid,
                "issue": "verdict 必须二选一（应修改/应保留）",
                "value": verdict,
            })
            report["ok"] = False
        for f in ("expression_features", "contextual_function", "handling_direction"):
            v = j.get(f)
            if not isinstance(v, str) or not v.strip():
                report["errors"].append({
                    "candidate_id": cid, "issue": "字段为空", "field": f,
                })
                report["ok"] = False

        stub["verdict"] = verdict
        stub["expression_features"] = j.get("expression_features", "")
        stub["contextual_function"] = j.get("contextual_function", "")
        stub["handling_direction"] = j.get("handling_direction", "")
        jev = j.get("evidence")
        if isinstance(jev, dict) and jev.get("quote"):
            stub["evidence"]["quote"] = jev["quote"]
        if isinstance(jev, dict) and jev.get("locator"):
            stub["evidence"]["locator"] = jev["locator"]
        report["filled"] += 1

    result["change_log"] = (result.get("change_log") or []) + [{
        "ts": now_iso(), "step": "fill",
        "note": "填入 %d/%d 项判定" % (report["filled"], len(jlist)),
    }]
    write_json(result_path, result)
    return report


# --------------------------------------------------------------------------- #
# evidence / check / merge
# --------------------------------------------------------------------------- #

def validate_evidence(draft_path, index_path, work_dir):
    draft, derr = load_json(draft_path)
    if draft is None:
        return {"ok": False, "errors": ["草稿 result.json 不可读：%s" % derr]}
    index, ierr = load_json(index_path)
    if index is None:
        return {"ok": False, "errors": ["material_index.json 不可读：%s" % ierr]}

    report = {"ok": True, "errors": [], "warnings": []}
    results = draft.get("result", [])
    idx_cands = index.get("candidates", []) if isinstance(index, dict) else []
    idx_by_id = {c.get("candidate_id"): c for c in idx_cands}

    for item in results:
        cid = item.get("candidate_id")
        verdict = item.get("verdict")
        if verdict not in VERDICTS:
            report["errors"].append({"candidate_id": cid, "issue": "verdict 非二选一",
                                     "value": verdict})
            report["ok"] = False
        ev = item.get("evidence") or {}
        if not (ev.get("quote") and str(ev["quote"]).strip()):
            report["errors"].append({"candidate_id": cid, "issue": "缺少逐字 quote"})
            report["ok"] = False
        if not (ev.get("locator") and str(ev["locator"]).strip()):
            report["warnings"].append({"candidate_id": cid, "issue": "locator 缺失或为 unknown"})
        ref = idx_by_id.get(cid)
        if ref and ref.get("quote") and ev.get("quote"):
            if not _text_match(ref["quote"], ev["quote"]):
                report["warnings"].append({
                    "candidate_id": cid, "issue": "quote 与材料索引不一致",
                    "index_quote": ref["quote"], "draft_quote": ev["quote"],
                })
        for k in ("rewritten", "rewrite", "replacement", "revised_text", "suggestion"):
            if isinstance(item.get(k), str) and item[k].strip():
                report["errors"].append({
                    "candidate_id": cid,
                    "issue": "不得输出改写稿（字段 %s 必须删除）" % k,
                })
                report["ok"] = False

    idx_ids = set(idx_by_id.keys())
    result_ids = [r.get("candidate_id") for r in results]
    missing = idx_ids - set(result_ids)
    extra = set(result_ids) - idx_ids
    if missing:
        report["errors"].append({"issue": "候选缺失", "ids": sorted(missing)})
        report["ok"] = False
    if extra:
        report["errors"].append({"issue": "候选越界（不得扩大范围）", "ids": sorted(extra)})
        report["ok"] = False

    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


def check_consistency(draft_path, index_path, work_dir, result_path=None):
    draft, derr = load_json(draft_path)
    if draft is None:
        return {"ok": False, "errors": ["result.json 不可读：%s" % derr],
                "checks": {}}
    index, _ierr = load_json(index_path)

    report = {"ok": True, "errors": [], "warnings": [], "checks": {}}
    results = draft.get("result", [])
    total = len(results)
    judged = sum(1 for r in results if r.get("verdict") in VERDICTS)
    kept = sum(1 for r in results if r.get("verdict") == "应保留")
    revised = sum(1 for r in results if r.get("verdict") == "应修改")
    report["checks"]["coverage"] = {"total": total, "judged": judged,
                                    "kept": kept, "revised": revised}

    if total == 0:
        report["errors"].append({"issue": "result 为空"})
        report["ok"] = False
    if judged < total:
        report["warnings"].append({"issue": "存在未判定候选", "judged": judged, "total": total})

    if draft.get("status") not in STATUS_VOCAB:
        report["errors"].append({"issue": "status 非法", "value": draft.get("status"),
                                 "allowed": list(STATUS_VOCAB)})
        report["ok"] = False
    if not draft.get("case_id"):
        report["errors"].append({"issue": "缺少 case_id"})
        report["ok"] = False
    if index and draft.get("case_id") != index.get("case_id"):
        report["warnings"].append({
            "issue": "case_id 与材料索引不一致",
            "result_case_id": draft.get("case_id"), "index_case_id": index.get("case_id"),
        })

    # 应保留项必须说明要保护的功能（S2/R3 边界保护）；应修改项说明保留内容
    for r in results:
        cid = r.get("candidate_id")
        dr = r.get("handling_direction") or ""
        if r.get("verdict") == "应保留" and not re.search(r"保护|保留|维持|不删|承担|界定", dr):
            report["warnings"].append({
                "candidate_id": cid,
                "issue": "应保留项的处理方向未说明须保护的功能",
            })
        if r.get("verdict") == "应修改" and not re.search(r"保留|维持|不删|仅清理|只清理|不改变", dr):
            report["warnings"].append({
                "candidate_id": cid,
                "issue": "应修改项的处理方向未说明不可丢失的信息",
            })

    # 缺口/冲突标记应进入 uncertainties
    draft_text = json.dumps(draft, ensure_ascii=False)
    for mark in ("待确认", "缺失", "冲突", "无法解析", "unknown", "待核"):
        if mark in draft_text and mark not in json.dumps(draft.get("uncertainties"), ensure_ascii=False):
            report["warnings"].append({"issue": "标记 '%s' 未在 uncertainties 中说明" % mark})

    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


def merge_reports(result_path, work_dir):
    result, err = load_json(result_path)
    if result is None or not isinstance(result, dict):
        return {"ok": False, "errors": ["result.json 不可读：%s" % err]}
    ev, _ = load_json(os.path.join(work_dir, "evidence_report.json"))
    chk, _ = load_json(os.path.join(work_dir, "check_report.json"))
    ev = ev or {}
    chk = chk or {}

    errors = list((ev.get("errors") or []) + (chk.get("errors") or []))
    warnings = list((ev.get("warnings") or []) + (chk.get("warnings") or []))
    result["errors"] = errors
    result["_last_check"] = {
        "ts": now_iso(),
        "errors": len(errors),
        "warnings": len(warnings),
        "checks": chk.get("checks", {}),
    }

    # 缺口并入 uncertainties（去重）
    unc = list(result.get("uncertainties") or [])
    have = {json.dumps(u, ensure_ascii=False, sort_keys=True) for u in unc}
    for w in warnings:
        entry = {"type": "check_warning", "detail": w}
        key = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        if key not in have:
            unc.append(entry)
            have.add(key)
    result["uncertainties"] = unc
    result["uncertainty"] = unc
    if errors:
        pend = list(result.get("pending_human") or [])
        pend.append({"type": "check_errors", "detail": errors})
        result["pending_human"] = pend

    results = result.get("result", [])
    judged = sum(1 for r in results if r.get("verdict") in VERDICTS)
    if results and judged == len(results) and not errors:
        result["status"] = "success"
        result["status_reason"] = "全部候选已判定，证据与结构校验通过"
    elif result.get("status") == "success":
        result["status"] = "partial"
        result["status_reason"] = "校验发现错误，状态由 success 降为 partial"

    result["change_log"] = (result.get("change_log") or []) + [{
        "ts": now_iso(), "step": "merge",
        "note": "合并证据/一致性报告：%d 错误，%d 警告，状态=%s" % (
            len(errors), len(warnings), result["status"]),
    }]
    write_json(result_path, result)
    return {"ok": not bool(errors), "errors": len(errors), "warnings": len(warnings),
            "status": result["status"]}


# --------------------------------------------------------------------------- #
# 自检夹具
# --------------------------------------------------------------------------- #

_XML_ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;"}


def _xml_escape(s):
    return "".join(_XML_ESC.get(c, c) for c in str(s))


def build_docx_bytes(paragraphs):
    """最小可解析 docx；paragraphs = [(text, highlight_val_or_None), ...]。"""
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    body = []
    for text, hl in paragraphs:
        rpr = ('<w:rPr><w:highlight w:val="%s"/></w:rPr>' % hl) if hl else ""
        body.append('<w:p><w:r>%s<w:t xml:space="preserve">%s</w:t></w:r></w:p>'
                    % (rpr, _xml_escape(text)))
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>'
           % (W_NS, "".join(body)))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc)
    return buf.getvalue()


def selfcheck():
    report = {"ok": True, "steps": [], "errors": []}
    tmp = tempfile.mkdtemp(prefix="ctxskill_selftest_")

    def step(name, fn):
        try:
            fn()
            report["steps"].append({"step": name, "ok": True})
        except Exception as exc:  # noqa: BLE001
            report["ok"] = False
            report["errors"].append({"step": name, "error": str(exc)})
            report["steps"].append({"step": name, "ok": False, "error": str(exc)})

    def happy_path():
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        wrk = os.path.join(tmp, "work")
        os.makedirs(inp)
        paragraphs = [
            ("引言。", None),
            ("值得注意的是，本研究旨在考察该效应。", "yellow"),
            ("方法部分首先进行采样，其次进行校准。", None),
            ("结果表明该因素显著相关，但仅限观察性样本。", "yellow"),
        ]
        docx = build_docx_bytes(paragraphs)
        case = {
            "case_id": "C01",
            "genre": "医学文献综述",
            "author_edit_scope": "不扩写、不重写，仅判定",
            "candidates": [
                {"candidate_id": "C01-1", "text": "值得注意的是，本研究旨在考察该效应"},
                {"candidate_id": "C01-2", "text": "结果表明该因素显著相关，但仅限观察性样本"},
            ],
            "docx_base64": base64.b64encode(docx).decode(),
        }
        write_json(os.path.join(inp, "case.json"), case)
        write_json(os.path.join(inp, "task.md"), "# 任务")

        boot = bootstrap_result(inp, out, wrk)
        assert boot["candidate_count"] == 2, boot
        idx, _ = load_json(os.path.join(wrk, "material_index.json"))
        assert len(idx["candidates"]) == 2
        assert idx["candidates"][0]["quote"].startswith("值得注意的是"), idx["candidates"]

        jobs = {"judgments": [
            {"candidate_id": "C01-1", "verdict": "应保留",
             "expression_features": "强调语+定义句",
             "contextual_function": "承担研究目的定义，非装饰性强调",
             "handling_direction": "保留强调语及其研究目的功能"},
            {"candidate_id": "C01-2", "verdict": "应修改",
             "expression_features": "程度排序+因果限定",
             "contextual_function": "证据边界",
             "handling_direction": "仅清理装饰性程度词，保留观察性样本限制"},
        ]}
        write_json(os.path.join(wrk, "judgments.json"), jobs)
        fill_result(os.path.join(out, "result.json"), os.path.join(wrk, "judgments.json"))
        validate_evidence(os.path.join(out, "result.json"),
                          os.path.join(wrk, "material_index.json"), wrk)
        check_consistency(os.path.join(out, "result.json"),
                          os.path.join(wrk, "material_index.json"), wrk)
        merge_reports(os.path.join(out, "result.json"), wrk)
        final, _ = load_json(os.path.join(out, "result.json"))
        assert final["status"] == "success", final
        assert len(final["result"]) == 2
        assert all(r["verdict"] in VERDICTS for r in final["result"])

    def negative_verdict():
        inp = os.path.join(tmp, "input_bad")
        out = os.path.join(tmp, "output_bad")
        wrk = os.path.join(tmp, "work_bad")
        os.makedirs(inp)
        docx = build_docx_bytes([("值得注意的表达。", "yellow")])
        write_json(os.path.join(inp, "case.json"), {
            "case_id": "C01",
            "candidates": [{"candidate_id": "C01-1", "text": "值得注意的表达"}],
            "docx_base64": base64.b64encode(docx).decode(),
        })
        bootstrap_result(inp, out, wrk)
        write_json(os.path.join(wrk, "judgments.json"), {"judgments": [
            {"candidate_id": "C01-1", "verdict": "保留",  # 非法：非“应保留”
             "expression_features": "x", "contextual_function": "y",
             "handling_direction": "z"},
        ]})
        fill_result(os.path.join(out, "result.json"), os.path.join(wrk, "judgments.json"))
        rep = validate_evidence(os.path.join(out, "result.json"),
                                os.path.join(wrk, "material_index.json"), wrk)
        assert rep["ok"] is False, rep

    def empty_input():
        inp = os.path.join(tmp, "input_empty")
        out = os.path.join(tmp, "output_empty")
        wrk = os.path.join(tmp, "work_empty")
        os.makedirs(inp)
        boot = bootstrap_result(inp, out, wrk)
        res, _ = load_json(os.path.join(out, "result.json"))
        assert boot["status"] == "failed", boot
        assert res["status"] == "failed"

    def bad_json():
        inp = os.path.join(tmp, "input_badjson")
        out = os.path.join(tmp, "output_badjson")
        wrk = os.path.join(tmp, "work_badjson")
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        boot = bootstrap_result(inp, out, wrk)
        res, _ = load_json(os.path.join(out, "result.json"))
        assert res["status"] in STATUS_VOCAB, boot

    step("happy_path", happy_path)
    step("negative_verdict", negative_verdict)
    step("empty_input", empty_input)
    step("bad_json", bad_json)
    return report


if __name__ == "__main__":
    r = selfcheck()
    print(json.dumps(r, ensure_ascii=False, indent=2))
    sys.exit(0 if r.get("ok") else 1)
