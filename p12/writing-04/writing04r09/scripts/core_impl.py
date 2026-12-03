#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 语境判别 Skill 的确定性实现（纯标准库）。

只承担可确定的部分，不生成科研判断内容：
  1) 扫描 /input，发现 .docx / .json / .txt / .md；
  2) 解析 Word 黄色高亮，抽取候选逐字原文与上下文；
  3) 与脚本候选清单交叉，产出 candidates.json；
  4) 落盘 result.json 的 partial 骨架；
  5) 校验 result.json 的覆盖、二元、溯源、越界；
  6) 把校验报告合并回 result.json。

二元判断（应修改 / 应保留）由模型依据 SKILL.md 与 references/ 完成。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MAX_FILE_SIZE = 2 * 1024 * 1024

VERDICTS = ("应修改", "应保留")
VERDICT_ALIASES = {"revise": "应修改", "keep": "应保留"}
DEFAULT_CONTRACT = ["case_id", "result", "evidence", "status", "uncertainties"]

ID_RE = re.compile(r"(?<![A-Za-z0-9])(P\d{2}|C\d{2})-(\d+)(?!\d)")
CASE_RE = re.compile(r"(C\d{2}|P\d{2})(?!\d)")
_SENT_RE = re.compile(r"[^。！？；.!?;]+[。！？；.!?;]*")

SKIP_ID_FILES = {"task.md", "task-instruction.txt", "output-requirements.md"}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


# --------------------------------------------------------------------------- #
# 基础文件 IO（容错）
# --------------------------------------------------------------------------- #
def read_text(path: str) -> str:
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_json(path: str):
    try:
        return json.loads(read_text(path))
    except Exception:
        return None


def write_json(path: str, obj) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


# --------------------------------------------------------------------------- #
# Word (.docx) 解析：黄色高亮候选 + 段落文本
# --------------------------------------------------------------------------- #
def _run_text(run) -> str:
    parts = []
    for child in run.iter():
        ln = _local(child.tag)
        if ln == "t":
            parts.append(child.text or "")
        elif ln in ("tab", "br", "cr"):
            parts.append(" ")
    return "".join(parts)


def _run_highlighted(run) -> bool:
    rpr = run.find(f"{{{W_NS}}}rPr")
    if rpr is None:
        return False
    for h in rpr.iter():
        if _local(h.tag) == "highlight":
            val = (h.get(f"{{{W_NS}}}val") or "").lower()
            if val in ("yellow", "ffff00"):
                return True
    return False


def extract_docx(path: str) -> dict:
    """返回 {'paragraphs':[...], 'text':...}；失败返回 {'error':...}。"""
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
    except Exception as e:  # noqa: BLE001
        return {"error": str(e), "paragraphs": [], "text": ""}
    try:
        root = ET.fromstring(xml)
    except Exception as e:  # noqa: BLE001
        return {"error": "xml parse: %s" % e, "paragraphs": [], "text": ""}

    body = next((el for el in root.iter() if _local(el.tag) == "body"), None)
    paragraphs = []
    if body is not None:
        for i, p in enumerate(body):
            if _local(p.tag) != "p":
                continue
            runs = [r for r in p.iter() if _local(r.tag) == "r"]
            text = ""
            spans = []
            for r in runs:
                seg = _run_text(r)
                if not seg:
                    continue
                start = len(text)
                text += seg
                if _run_highlighted(r):
                    spans.append({"text": seg, "start": start, "end": len(text)})
            if text.strip() or spans:
                paragraphs.append({"index": i + 1, "text": text, "spans": spans})
    full_text = "\n".join(p["text"] for p in paragraphs)
    return {"paragraphs": paragraphs, "text": full_text}


def _span_context(text: str, start: int, end: int) -> dict:
    matches = list(_SENT_RE.finditer(text))
    idx = -1
    for i, m in enumerate(matches):
        if m.start() <= start and m.end() >= end:
            idx = i
            break
    if idx < 0:
        for i, m in enumerate(matches):
            if m.start() <= start < m.end():
                idx = i
                break
    current = matches[idx].group(0).strip() if 0 <= idx < len(matches) else ""
    before = matches[idx - 1].group(0).strip() if idx > 0 else ""
    after = matches[idx + 1].group(0).strip() if 0 <= idx < len(matches) - 1 else ""
    if not current:
        current = text[max(0, start - 40): min(len(text), end + 40)].strip()
    return {"sentence": current, "before": before, "after": after}


# --------------------------------------------------------------------------- #
# 候选清单发现
# --------------------------------------------------------------------------- #
def _merge_case_meta(meta: dict, obj) -> None:
    if not isinstance(obj, dict):
        return
    for k in ("case_id", "id"):
        if obj.get(k) and not meta.get("case_id"):
            meta["case_id"] = str(obj[k])
    if isinstance(obj.get("output_contract"), (list, dict)):
        meta["output_contract"] = obj["output_contract"]
    for k in ("lock", "locked", "locked_segments", "lock_requirements"):
        if obj.get(k):
            meta.setdefault("lock_requirements", obj[k])
    for k in ("edit_scope", "author_scope", "genre", "domain", "体裁"):
        if obj.get(k) is not None and k not in meta:
            meta[k] = obj[k]


def _collect_candidates(obj, cand_map: dict, source_rel: str) -> None:
    def walk(o):
        if isinstance(o, dict):
            cid = None
            for k in ("candidate_id", "id", "cid"):
                if isinstance(o.get(k), str):
                    cid = o[k]
                    break
            if cid and ID_RE.fullmatch(cid):
                entry = cand_map.setdefault(cid, {"candidate_id": cid, "source_file": source_rel})
                for k in ("text", "quote", "expression", "highlight", "candidate_text", "anchor"):
                    v = o.get(k)
                    if isinstance(v, str) and v.strip():
                        entry["quote"] = v.strip()
                        break
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for it in o:
                walk(it)

    walk(obj)


def _match_anchor_to_candidate(anchor_quote: str, cand_map: dict):
    if not anchor_quote:
        return None
    for cid, c in cand_map.items():
        q = (c.get("quote") or "").strip()
        if q and (q == anchor_quote or q in anchor_quote or anchor_quote in q):
            return cid
    return None


def discover_candidates(input_dir: str) -> dict:
    """扫描输入目录，产出候选清单与候选锚点。"""
    manifest = []
    case_meta = {}
    cand_map = {}   # id -> {candidate_id, quote?, source_file}
    anchors = []    # docx 高亮锚点

    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            if sz > MAX_FILE_SIZE:
                manifest.append({"path": rel, "skipped": "too_large"})
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext == ".docx":
                item = {"path": rel, "type": "docx"}
                manifest.append(item)
                ex = extract_docx(p)
                if ex.get("error"):
                    item["error"] = ex["error"]
                    continue
                for para in ex["paragraphs"]:
                    for sp in para.get("spans", []):
                        q = sp["text"]
                        ctx = _span_context(para["text"], sp["start"], sp["end"])
                        nearby_text = para["text"][: sp["start"]] + para["text"][sp["end"]:]
                        m = ID_RE.search(nearby_text)
                        anchors.append({
                            "source_file": rel,
                            "paragraph_index": para["index"],
                            "quote": q,
                            "context_sentence": ctx["sentence"],
                            "context_before": ctx["before"],
                            "context_after": ctx["after"],
                            "nearby_candidate_id": m.group(0) if m else None,
                        })
            elif ext == ".json":
                item = {"path": rel, "type": "json"}
                manifest.append(item)
                obj = load_json(p)
                if obj is None:
                    item["error"] = "bad_json"
                    continue
                _merge_case_meta(case_meta, obj)
                _collect_candidates(obj, cand_map, rel)
            elif ext in (".txt", ".md"):
                manifest.append({"path": rel, "type": "text"})
                if os.path.basename(fn) in SKIP_ID_FILES:
                    continue
                text = read_text(p)
                for m in ID_RE.finditer(text):
                    cand_map.setdefault(m.group(0),
                                        {"candidate_id": m.group(0), "source_file": rel})

    # 高亮附近标注的编号也纳入候选集合
    for a in anchors:
        if a.get("nearby_candidate_id"):
            cand_map.setdefault(a["nearby_candidate_id"],
                                {"candidate_id": a["nearby_candidate_id"],
                                 "source_file": a["source_file"]})

    candidate_ids = sorted(cand_map.keys())

    # 绑定锚点：优先附近编号，其次逐字 quote 匹配
    bound_by_id = {}
    unbound_anchors = []
    for a in anchors:
        cid = a.get("nearby_candidate_id") or _match_anchor_to_candidate(a["quote"], cand_map)
        if cid:
            bound_by_id.setdefault(cid, a)
        else:
            unbound_anchors.append(a)

    candidates = []
    for cid in candidate_ids:
        base = cand_map.get(cid) or {}
        entry = {"candidate_id": cid, "bound": False}
        if base.get("quote"):
            entry["quote"] = base["quote"]
        if base.get("source_file"):
            entry["source_file"] = base["source_file"]
        anchor = bound_by_id.get(cid)
        if anchor:
            entry.update(anchor)
            entry["bound"] = True
        candidates.append(entry)

    case_id = _derive_case_id(case_meta, candidate_ids, manifest)
    return {
        "case_id": case_id,
        "candidate_ids": candidate_ids,
        "candidates": candidates,
        "unbound_candidates": [c for c in candidate_ids if not bound_by_id.get(c)],
        "unbound_highlights": unbound_anchors,
        "output_contract": case_meta.get("output_contract"),
        "case_meta": case_meta,
        "manifest": manifest,
    }


def _derive_case_id(meta: dict, candidate_ids, manifest) -> str:
    for k in ("case_id", "id"):
        v = meta.get(k)
        if v:
            m = CASE_RE.search(str(v))
            if m:
                return m.group(1)
    if candidate_ids:
        return sorted(candidate_ids)[0].split("-")[0]
    for item in manifest:
        m = CASE_RE.search(os.path.basename(str(item.get("path", ""))))
        if m:
            return m.group(1)
    return meta.get("case_id") or meta.get("id") or "unknown"


# --------------------------------------------------------------------------- #
# Step 0：骨架落盘
# --------------------------------------------------------------------------- #
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    discovery = discover_candidates(input_dir)
    case_id = discovery["case_id"]
    contract = discovery["output_contract"] or list(DEFAULT_CONTRACT)
    manifest = discovery["manifest"]

    has_input = any(m.get("type") in ("docx", "json", "text") and not m.get("skipped")
                    for m in manifest)
    has_candidates = bool(discovery["candidate_ids"]) or bool(discovery["unbound_highlights"])
    valid_json = any(m.get("type") == "json" and not m.get("error") for m in manifest)
    parse_errors = [m for m in manifest if m.get("error")]
    if not has_input:
        status = "insufficient_evidence"
    elif has_candidates or valid_json:
        status = "partial"
    elif parse_errors:
        status = "input_error"
    else:
        status = "insufficient_evidence"

    ts = _now()
    result = {
        "case_id": case_id,
        "status": status,
        "result": [],
        "evidence": [],
        "uncertainties": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": ts, "step": "init", "note": "落盘 partial 骨架"}],
        "errors": [],
        "degradations": [{"path": m["path"], "error": m["error"]} for m in parse_errors],
        "output_contract": contract,
        "runtime": {"model": "unknown", "seed": None, "started_at": ts},
    }
    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "material_index.json"),
               {"manifest": manifest, "case_meta": discovery["case_meta"]})
    write_json(os.path.join(work_dir, "contract_meta.json"),
               {"output_contract": contract, "case_id": case_id})
    write_json(os.path.join(work_dir, "candidates.json"), discovery)
    return {
        "case_id": case_id,
        "status": status,
        "candidate_count": len(discovery["candidate_ids"]),
        "highlight_count": len(discovery["unbound_highlights"]),
    }


# --------------------------------------------------------------------------- #
# Step 2：覆盖 / 二元 / 溯源 / 越界校验
# --------------------------------------------------------------------------- #
def validate_result(result_path: str, input_dir: str, work_dir: str) -> dict:
    rep = {"ok": True, "errors": [], "warnings": [], "checks": {}}
    result = load_json(result_path)
    if result is None:
        rep["ok"] = False
        rep["errors"].append("result.json 不可解析")
        return rep

    for k in DEFAULT_CONTRACT:
        if k not in result:
            rep["errors"].append("缺少顶层字段 %s" % k)
            rep["ok"] = False

    cand = load_json(os.path.join(work_dir, "candidates.json")) or {}
    cand_case_id = cand.get("case_id")
    if cand_case_id and result.get("case_id") and cand_case_id != result.get("case_id"):
        rep["warnings"].append("case_id 与输入不一致：result=%s, 输入=%s"
                               % (result.get("case_id"), cand_case_id))

    items = result.get("result")
    if not isinstance(items, list):
        rep["errors"].append("result 应为数组")
        rep["ok"] = False
        items = []

    ids_in_result = []
    cand_map = {c.get("candidate_id"): c for c in (cand.get("candidates") or [])}
    for it in items:
        if not isinstance(it, dict):
            rep["errors"].append("result 项应为对象")
            rep["ok"] = False
            continue
        cid = it.get("candidate_id")
        ids_in_result.append(cid)
        for k in ("verdict", "triggered_features", "contextual_function",
                  "evidence", "handling_direction"):
            if not it.get(k):
                rep["errors"].append("%s 缺字段 %s" % (cid, k))
        v = it.get("verdict")
        if v in VERDICT_ALIASES:
            rep["warnings"].append("%s verdict 建议用规范值 %s" % (cid, VERDICT_ALIASES[v]))
        elif v not in VERDICTS:
            rep["errors"].append("%s verdict 非法值 %r（须为 应修改/应保留）" % (cid, v))
        ev = it.get("evidence")
        if isinstance(ev, dict):
            if not ev.get("locator"):
                rep["errors"].append("%s evidence 缺 locator" % cid)
            if not ev.get("quote"):
                rep["warnings"].append("%s evidence 缺 quote" % cid)
        else:
            rep["errors"].append("%s evidence 应为对象" % cid)
        for rk in ("rewrite", "revised_text", "改写", "替换稿", "suggestion_text"):
            val = it.get(rk)
            if isinstance(val, str) and val.strip():
                rep["errors"].append("%s 含疑似改写字段 %s，禁止输出改写稿" % (cid, rk))

    # 覆盖与越界
    expected = set(cand.get("candidate_ids") or [])
    got = {str(x) for x in ids_in_result if x}
    if expected:
        missing = expected - got
        extra = got - expected
        if missing:
            rep["errors"].append("覆盖缺失候选: %s" % sorted(missing))
            rep["ok"] = False
        if extra:
            rep["errors"].append("越界候选(超出清单): %s" % sorted(extra))
            rep["ok"] = False
        dupes = [x for x in ids_in_result if ids_in_result.count(x) > 1]
        if dupes:
            rep["errors"].append("重复候选: %s" % sorted(set(dupes)))
            rep["ok"] = False
    else:
        rep["warnings"].append("未发现结构化候选清单，无法核验覆盖范围")

    # quote 溯源抽查
    for it in items:
        cid = it.get("candidate_id")
        src = cand_map.get(cid)
        ev = it.get("evidence") if isinstance(it.get("evidence"), dict) else {}
        q = (ev.get("quote") or "").strip()
        sq = (src.get("quote") or "").strip() if src else ""
        if src and sq and q and not (q == sq or q in sq or sq in q):
            rep["warnings"].append("%s quote 与 Word 高亮不一致，需回查材料" % cid)

    rep["checks"]["coverage_expected"] = sorted(expected)
    rep["checks"]["items"] = len(items)
    if rep["errors"]:
        rep["ok"] = False
    return rep


# --------------------------------------------------------------------------- #
# Step 3：合并报告
# --------------------------------------------------------------------------- #
def merge_reports(result_path: str, work_dir: str) -> dict:
    result = load_json(result_path)
    if result is None:
        return {"ok": False, "error": "result.json 不可解析"}
    report = load_json(os.path.join(work_dir, "check_report.json")) or {}

    result.setdefault("sources", [])
    result.setdefault("uncertainties", [])
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("change_log", [])
    result.setdefault("errors", [])

    for w in report.get("warnings", []):
        if w not in result["uncertainties"]:
            result["uncertainties"].append(w)
    for e in report.get("errors", []):
        if e not in result["errors"]:
            result["errors"].append(e)
    result["check_report"] = report

    result["change_log"].append({"ts": _now(), "step": "merge", "note": "合并 check 报告"})

    items = result.get("result")
    if result.get("status") in ("insufficient_evidence", "input_error", "failed"):
        pass
    else:
        complete = bool(items) and bool(report.get("ok")) and not report.get("errors")
        result["status"] = "complete" if complete else "partial"

    write_json(result_path, result)
    return {"ok": True, "status": result["status"], "errors": len(report.get("errors", [])),
            "warnings": len(report.get("warnings", []))}


# --------------------------------------------------------------------------- #
# 自检夹具
# --------------------------------------------------------------------------- #
def _make_minimal_docx(path: str, paragraphs) -> None:
    body_parts = []
    for para in paragraphs:
        runs = []
        for text, hl in para["text_parts"]:
            hl_xml = '<w:highlight w:val="yellow"/>' if hl else ""
            runs.append(
                '<w:r><w:rPr>%s</w:rPr><w:t xml:space="preserve">%s</w:t></w:r>'
                % (hl_xml, text)
            )
        body_parts.append("<w:p>" + "".join(runs) + "</w:p>")
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>'
           % (W_NS, "".join(body_parts)))
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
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
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '</Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", doc_rels)


def selfcheck() -> dict:
    rep = {"ok": True, "steps": []}
    tmp = tempfile.mkdtemp(prefix="context_edit_selfcheck_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        _make_minimal_docx(os.path.join(inp, "C01_固定案例.docx"), [
            {"text_parts": [("该方案", False), ("仅适用于轻度患者", True),
                            ("，不适用于重症。", False)]},
        ])
        write_json(os.path.join(inp, "case.json"), {
            "id": "C01",
            "output_contract": list(DEFAULT_CONTRACT),
            "candidates": [{"candidate_id": "C01-1", "text": "仅适用于轻度患者"}],
        })
        b = bootstrap_result(inp, out, work)
        rep["steps"].append({"step": "init", "ok": b.get("status") == "partial",
                             "detail": b})

        result = load_json(os.path.join(out, "result.json"))
        result["result"] = [{
            "candidate_id": "C01-1", "verdict": "应保留",
            "triggered_features": "程度/范围限定表达",
            "contextual_function": "适用人群边界限定",
            "evidence": {"locator": "C01_固定案例.docx 第1段", "quote": "仅适用于轻度患者",
                         "context_quote": "该方案仅适用于轻度患者，不适用于重症。"},
            "handling_direction": "保留；删除会扩大适用人群并失真",
            "protected_info": "轻度/重症适用边界",
        }]
        result["evidence"] = [{"candidate_id": "C01-1",
                               "locator": "C01_固定案例.docx 第1段",
                               "quote": "仅适用于轻度患者"}]
        write_json(os.path.join(out, "result.json"), result)

        v = validate_result(os.path.join(out, "result.json"), inp, work)
        write_json(os.path.join(work, "check_report.json"), v)
        rep["steps"].append({"step": "check", "ok": v.get("ok"), "detail": v})

        m = merge_reports(os.path.join(out, "result.json"), work)
        rep["steps"].append({"step": "merge", "ok": m.get("ok"), "detail": m})
        rep["ok"] = all(s["ok"] for s in rep["steps"]) and bool(v.get("ok"))
        rep["final_status"] = m.get("status")
    except Exception as e:  # noqa: BLE001
        rep["ok"] = False
        rep["error"] = repr(e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return rep
