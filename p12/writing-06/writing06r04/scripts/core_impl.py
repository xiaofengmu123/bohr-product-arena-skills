#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — shared implementation for the defensive-expression editor Skill.

Pure standard library. This module never generates scientific content; it only
discovers material files, writes a partial result skeleton, and validates the
traceability between the revised draft, the change ledger and the material index.

Conventions (see references/conventions.md):
  * [A:edit_id]   -> a change anchor in the revised draft, defined in changes.json
  * [S:claim_id]  -> a factual claim anchor, defined in material_index.json#claims
  * [Q:item_id]   -> an optional protected-qualification anchor, defined in
                     material_index.json#protected
  * [待确认]/[待核]/[缺失]/[冲突待确认]/[无法解析] -> pending markers that must be
                     echoed in result.json#uncertainties
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone

ENC_FALLBACKS = ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1")
TEXT_EXTS = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".tex",
             ".bib", ".yaml", ".yml", ".html", ".xml", ".rst"}
PDF_EXTS = {".pdf"}
SKIP_NAMES = {"case.json", "case.yaml", "case.yml", "task.md", "task.txt",
              "output-contract.md", "resources.yaml", "challenge.json",
              "GITHUB_URL.txt", "result.json"}

MARKER_RE = re.compile(r"\[([ASQ]):([A-Za-z0-9_\-\.]+)\]")
PENDING_RE = re.compile(r"\[(待确认|待核|缺失|冲突待确认|无法解析)\]")

# Change-ledger types. Entries in REQUIRE_BASIS must carry a material_locator
# and a verbatim material_quote; the others only require a locator.
CHANGE_TYPES = {
    "remove_unfounded_doubt",       # D1 无据疑虑
    "remove_strawman_self_denial",  # D2 强主张自否
    "remove_vague_concession",      # D3 空泛退让
    "soften_overclaim",             # 过度主张改为与证据强度一致
    "retain_qualification",         # 必要限定，保留（可精简但保留事实）
    "keep",                         # 原文合适，保持原样
    "reword",                       # 仅改顺拗口表达，不改事实强度
}
REQUIRE_BASIS = {
    "remove_unfounded_doubt", "remove_strawman_self_denial",
    "remove_vague_concession", "soften_overclaim",
}

PROTECTED_TYPES = {
    "data", "comparator", "negative_result", "design_limitation",
    "reported_limitation", "followup_suggestion", "scope_boundary",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_text(s) -> str:
    if s is None:
        return ""
    s = str(s)
    s = s.replace("\u3000", " ")
    s = re.sub(r"[ \t\r\n\f\v]+", " ", s)
    return s.strip()


def strip_markers(text: str) -> str:
    return MARKER_RE.sub("", text)


def read_text(path: str, limit: int = 2_000_000):
    """Return (text, truncated_flag). Never raises; unreadable files return ("", False)."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(limit + 1)
    except OSError:
        return "", False
    truncated = len(data) > limit
    if truncated:
        data = data[:limit]
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for enc in ENC_FALLBACKS:
        try:
            return data.decode(enc), truncated
        except (UnicodeDecodeError, ValueError):
            continue
    return data.decode("utf-8", errors="replace"), truncated


def read_json(path: str):
    """Return (obj_or_None, err_string_or_None)."""
    try:
        text, _ = read_text(path)
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001 - robust degradation is the point
        return None, "{}: {}".format(type(exc).__name__, exc)


def _write_json(path: str, obj) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def _sha256_file(path: str) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _find_case_file(input_dir: str):
    for fn in ("case.json", "case.yaml", "case.yml"):
        p = os.path.join(input_dir, fn)
        if os.path.isfile(p):
            return p
    if os.path.isdir(input_dir):
        try:
            names = sorted(os.listdir(input_dir))
        except OSError:
            names = []
        for fn in names:
            if fn.lower().startswith("case") and fn.lower().endswith(".json"):
                return os.path.join(input_dir, fn)
    return None


def discover_materials(input_dir: str):
    """Scan /input and /input/materials for content files, skipping control files."""
    materials = []
    seen = set()
    roots = [os.path.join(input_dir, "materials"), input_dir]
    for root in roots:
        if not os.path.isdir(root):
            continue
        for base, _dirs, files in os.walk(root):
            for fn in sorted(files):
                if fn in SKIP_NAMES or fn.startswith("."):
                    continue
                p = os.path.abspath(os.path.join(base, fn))
                if p in seen:
                    continue
                seen.add(p)
                materials.append({"path": p, "name": fn,
                                  "ext": os.path.splitext(fn)[1].lower()})
    return materials


def _extract_pdf(pdf_path: str, out_txt: str):
    exe = shutil.which("pdftotext")
    if not exe:
        return False, "pdftotext 不可用"
    try:
        cp = subprocess.run([exe, "-enc", "UTF-8", pdf_path, out_txt],
                            capture_output=True, timeout=120)
        if cp.returncode == 0 and os.path.isfile(out_txt):
            return True, ""
        return False, "pdftotext 返回码 {}".format(cp.returncode)
    except Exception as exc:  # noqa: BLE001
        return False, "pdftotext 失败: {}".format(exc)


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    """Step 0: build material index + honest partial result skeleton."""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    errors, degradations = [], []

    case_path = _find_case_file(input_dir)
    case = None
    if case_path is not None:
        case, err = read_json(case_path)
        if err:
            errors.append("case.json 解析失败: {}".format(err))
            case = None

    task_text = ""
    for fn in ("task.md", "task.txt"):
        p = os.path.join(input_dir, fn)
        if os.path.isfile(p):
            task_text, _ = read_text(p)
            break

    case_id = ""
    if case is not None:
        case_id = str(case.get("id") or case.get("case_id") or "").strip()
    if not case_id:
        case_id = os.path.splitext(os.path.basename(case_path or ""))[0] or "unknown_case"

    output_contract = {}
    if case is not None and isinstance(case.get("output_contract"), dict):
        output_contract = case["output_contract"]

    materials = discover_materials(input_dir)
    material_index = {
        "case_id": case_id,
        "input_dir": os.path.abspath(input_dir),
        "materials": [],
        "original_manuscript_id": None,
        "claims": [],
        "protected": [],
        "conflicts": [],
        "gaps": [],
    }

    extracted_dir = os.path.join(work_dir, "extracted")
    os.makedirs(extracted_dir, exist_ok=True)

    for m in materials:
        mid = "M{}".format(len(material_index["materials"]) + 1)
        entry = {
            "id": mid,
            "path": m["path"],
            "name": m["name"],
            "ext": m["ext"],
            "size": os.path.getsize(m["path"]) if os.path.isfile(m["path"]) else 0,
            "sha256": _sha256_file(m["path"]),
            "text_path": None,
            "parse_status": "unparsed",
            "kind": "unknown",
            "preview": "",
            "note": "",
        }
        ext = m["ext"]
        if ext in TEXT_EXTS:
            text, truncated = read_text(m["path"])
            if text.strip():
                entry["parse_status"] = "ok"
                entry["text_path"] = m["path"]
                entry["preview"] = text[:240]
                if truncated:
                    entry["note"] = "truncated_at_2MB"
                    degradations.append("{} 超过 2MB，仅索引前 2MB".format(m["name"]))
            else:
                entry["parse_status"] = "empty"
                entry["note"] = "empty_or_unreadable"
        elif ext in PDF_EXTS:
            out_txt = os.path.join(extracted_dir, mid + ".txt")
            ok, msg = _extract_pdf(m["path"], out_txt)
            if ok:
                entry["parse_status"] = "ok"
                entry["text_path"] = out_txt
                text, _ = read_text(out_txt)
                entry["preview"] = text[:240]
            else:
                entry["parse_status"] = "unparsed"
                entry["note"] = msg
                degradations.append("{}: {}".format(m["name"], msg))
        else:
            entry["note"] = "unsupported_ext_needs_manual_parse"
            degradations.append("{}: 无法自动解析（{}），需人工/OCR".format(m["name"], ext))
        material_index["materials"].append(entry)

    # Honest status selection.
    if case_path is None:
        if material_index["materials"]:
            status = "partial"
            errors.append("未找到 case.json，仅处理材料")
        else:
            status = "insufficient_evidence"
    elif case is None:
        status = "input_error"
    elif not material_index["materials"]:
        status = "insufficient_evidence"
    else:
        status = "partial"

    result = {
        "case_id": case_id,
        "status": status,
        "result": {
            "text": "",
            "format": "markdown",
            "path": os.path.join(os.path.abspath(output_dir), "manuscript.md"),
            "changes_path": os.path.join(os.path.abspath(output_dir), "changes.md"),
        },
        "evidence": {"changes": [], "protected": [], "sources": []},
        "sources": [],
        "uncertainties": [],
        "uncertainty": [],
        "pending_human": [],
        "limitations": [],
        "errors": errors,
        "degradations": degradations,
        "change_log": [
            {"ts": now_iso(), "step": "init",
             "note": "骨架落盘；材料索引已生成（{} 个材料文件）".format(
                 len(material_index["materials"]))}
        ],
    }
    for key, val in output_contract.items():
        if key not in result:
            result[key] = val if val is not None else None

    _write_json(os.path.join(work_dir, "material_index.json"), material_index)
    _write_json(os.path.join(work_dir, "contract_meta.json"), {
        "output_contract_keys": list(output_contract.keys()),
        "case_file": case_path,
        "task_preview": task_text[:500],
        "generated_at": now_iso(),
    })
    _write_json(os.path.join(output_dir, "result.json"), result)
    return result


def _load_ledger(work_dir: str):
    data, _err = read_json(os.path.join(work_dir, "changes.json"))
    if isinstance(data, dict) and isinstance(data.get("changes"), list):
        return data
    return {"changes": []}


def _material_text(entry) -> str:
    path = entry.get("text_path") or entry.get("path") or ""
    if not path or not os.path.isfile(path):
        return ""
    text, _ = read_text(path)
    return text


def validate_evidence(draft_path: str, index_path: str, work_dir: str):
    """Check [A:]/[S:]/[Q:] markers against changes.json and material_index."""
    draft, _ = read_text(draft_path)
    index, _ = read_json(index_path)
    if not isinstance(index, dict):
        index = {}
    materials = {m["id"]: m for m in index.get("materials", []) if isinstance(m, dict)}
    claims = {c.get("claim_id"): c for c in index.get("claims", []) if isinstance(c, dict)}
    protected = {p.get("item_id"): p for p in index.get("protected", []) if isinstance(p, dict)}
    ledger = _load_ledger(work_dir)
    changes = [c for c in ledger.get("changes", []) if isinstance(c, dict)]
    changes_by_id = {str(c.get("edit_id")): c for c in changes}

    issues = []
    markers = MARKER_RE.findall(draft)
    a_ids = {m[1] for m in markers if m[0] == "A"}
    s_ids = {m[1] for m in markers if m[0] == "S"}
    q_ids = {m[1] for m in markers if m[0] == "Q"}

    for aid in sorted(a_ids):
        if aid not in changes_by_id:
            issues.append("[A:{}] 在修订稿出现但 change ledger 无定义".format(aid))
    for sid in sorted(s_ids):
        if sid not in claims:
            issues.append("[S:{}] 在修订稿出现但 material_index.claims 无定义".format(sid))
    for qid in sorted(q_ids):
        if qid not in protected:
            issues.append("[Q:{}] 在修订稿出现但 material_index.protected 无定义".format(qid))

    for cid, c in changes_by_id.items():
        if cid not in a_ids:
            issues.append("[A:{}] 在 ledger 定义但修订稿未使用".format(cid))
        ctype = str(c.get("type", ""))
        if ctype not in CHANGE_TYPES:
            issues.append("[A:{}] 未知 type={!r}".format(cid, ctype))
        if not normalize_text(c.get("quote_before")):
            issues.append("[A:{}] 缺少 quote_before".format(cid))
        if ctype in REQUIRE_BASIS:
            if not normalize_text(c.get("material_locator")):
                issues.append("[A:{}] 缺少 material_locator（{} 需要材料依据）".format(cid, ctype))
            if not normalize_text(c.get("material_quote")):
                issues.append("[A:{}] 缺少 material_quote（{} 需要逐字依据）".format(cid, ctype))

    # quote_before must be verbatim locatable in the original manuscript.
    orig_id = index.get("original_manuscript_id")
    orig_norm = ""
    if orig_id and orig_id in materials:
        orig_norm = normalize_text(_material_text(materials[orig_id]))
    if orig_norm:
        for cid, c in changes_by_id.items():
            qb = normalize_text(c.get("quote_before"))
            if qb and qb not in orig_norm:
                issues.append("[A:{}] quote_before 无法在原稿中逐字定位".format(cid))

    # non-empty quote_after must appear in the marker-stripped revised draft.
    draft_norm = normalize_text(strip_markers(draft))
    for cid, c in changes_by_id.items():
        qa = normalize_text(c.get("quote_after"))
        if qa and qa not in draft_norm:
            issues.append("[A:{}] quote_after 无法在修订稿中定位".format(cid))

    report = {
        "draft_markers": {"A": sorted(a_ids), "S": sorted(s_ids), "Q": sorted(q_ids)},
        "issues": issues,
        "counts": {"changes": len(changes_by_id), "claims": len(claims),
                   "protected": len(protected)},
        "ok": not issues,
    }
    _write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


def check_consistency(draft_path: str, index_path: str, work_dir: str, result_path=None):
    """Boundary-protection check: protected key_tokens must survive in the draft."""
    draft, _ = read_text(draft_path)
    index, _ = read_json(index_path)
    if not isinstance(index, dict):
        index = {}
    issues = []
    protected_items = [p for p in index.get("protected", []) if isinstance(p, dict)]
    draft_norm = normalize_text(strip_markers(draft))

    dropped = []
    for item in protected_items:
        missing = []
        for tok in item.get("key_tokens", []) or []:
            tok_norm = normalize_text(tok)
            if tok_norm and tok_norm not in draft_norm:
                missing.append(tok)
        if missing:
            dropped.append({
                "item_id": item.get("item_id"),
                "type": item.get("type"),
                "missing_tokens": missing,
                "quote": item.get("quote", ""),
                "locator": item.get("locator", ""),
            })

    pending_in_draft = list(dict.fromkeys(PENDING_RE.findall(draft)))
    result = None
    if result_path:
        result, err = read_json(result_path)
        if err:
            issues.append("result.json 不可解析: {}".format(err))
        else:
            if not result.get("case_id"):
                issues.append("result.json 缺 case_id")
            rt = result.get("result")
            if isinstance(rt, dict):
                if not normalize_text(rt.get("text")):
                    issues.append("result.result.text 为空")
            elif not normalize_text(rt):
                issues.append("result 为空")
            unc_text = json.dumps(result.get("uncertainties", []), ensure_ascii=False)
            for marker in pending_in_draft:
                if marker not in unc_text:
                    issues.append("正文标记 [{}] 未在 result.json.uncertainties 中说明".format(marker))

    report = {
        "protected_items": len(protected_items),
        "dropped_or_missing": dropped,
        "pending_markers": pending_in_draft,
        "issues": issues,
        "ok": (not dropped) and (not issues),
    }
    _write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


def _dedupe(items):
    out, seen = [], set()
    for x in items or []:
        key = str(x)
        if key not in seen:
            seen.add(key)
            out.append(x)
    return out


def merge_reports(result_path: str, work_dir: str):
    """Merge evidence/check reports into result.json and settle the status."""
    result, err = read_json(result_path)
    if err:
        return {"ok": False, "error": err}
    ev, _ = read_json(os.path.join(work_dir, "evidence_report.json"))
    chk, _ = read_json(os.path.join(work_dir, "check_report.json"))
    ledger = _load_ledger(work_dir)
    index, _ = read_json(os.path.join(work_dir, "material_index.json"))
    if not isinstance(ev, dict):
        ev = {}
    if not isinstance(chk, dict):
        chk = {}
    if not isinstance(index, dict):
        index = {}

    result["evidence"] = result.get("evidence") or {}
    result["evidence"]["changes"] = ledger.get("changes", [])
    result["evidence"]["protected"] = index.get("protected", [])
    result["evidence"]["sources"] = index.get("claims", [])
    result["sources"] = index.get("claims", [])

    issues = _dedupe((ev.get("issues") or []) + (chk.get("issues") or []))
    for d in chk.get("dropped_or_missing") or []:
        issues.append("受保护条目 {}({}) 关键要素未在修订稿定位: {}".format(
            d.get("item_id"), d.get("type"), d.get("missing_tokens")))

    degr_hits = [i for i in issues if ("pdftotext" in i or "无法自动解析" in i
                                       or "OCR" in i or "超长" in i or "无法解析" in i)]
    err_hits = [i for i in issues if ("失败" in i or "不可解析" in i or "空" in i
                                      or "缺 case_id" in i or "缺少" in i)]
    result["limitations"] = _dedupe((result.get("limitations") or []) + degr_hits)
    result["errors"] = _dedupe((result.get("errors") or []) + err_hits)

    rt = result.get("result")
    has_text = isinstance(rt, dict) and bool(normalize_text(rt.get("text")))
    if has_text and ev.get("ok") and chk.get("ok") and result.get("case_id"):
        result["status"] = "complete"
    elif has_text:
        result["status"] = "partial"
    # keep insufficient_evidence / input_error if there is no deliverable yet

    result["uncertainty"] = result.get("uncertainties") or result.get("uncertainty") or []
    result["change_log"] = result.get("change_log") or []
    result["change_log"].append({
        "ts": now_iso(), "step": "merge",
        "note": "evidence issues={}, check issues={}, status={}".format(
            len(ev.get("issues", [])), len(chk.get("issues", [])), result["status"]),
    })
    _write_json(result_path, result)
    return result


def selfcheck():
    """Minimal fixture: bootstrap -> refine index -> draft -> validate/check/merge,
    plus empty-input and bad-JSON degradation paths."""
    tmp = tempfile.mkdtemp(prefix="dedef_skill_")
    steps = []
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(os.path.join(inp, "materials"))
        _write_json(os.path.join(inp, "case.json"), {
            "id": "selfcheck-case",
            "output_contract": {
                "result": {"text": "", "format": "markdown"},
                "evidence": [], "uncertainties": [],
            },
        })
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# 自检任务\n")
        orig = ("结果提示治疗有效，但必须强调，这或许只是偶然，且可能无法排除所有混杂因素。"
                "本研究为非随机设计，随访失访率为 12%。")
        with open(os.path.join(inp, "materials", "manuscript.md"), "w", encoding="utf-8") as fh:
            fh.write(orig)
        with open(os.path.join(inp, "materials", "record.md"), "w", encoding="utf-8") as fh:
            fh.write("n=128；非随机设计；随访失访率 12%。未报告混杂因素。")

        r = bootstrap_result(inp, out, work)
        assert r["case_id"] == "selfcheck-case"
        assert r["status"] == "partial"
        steps.append("bootstrap")

        index, _ = read_json(os.path.join(work, "material_index.json"))
        mid = next(m["id"] for m in index["materials"] if m["name"] == "manuscript.md")
        index["original_manuscript_id"] = mid
        index["protected"] = [
            {"item_id": "P1", "type": "design_limitation", "quote": "本研究为非随机设计",
             "locator": "M2#1", "key_tokens": ["非随机设计"]},
            {"item_id": "P2", "type": "data", "quote": "随访失访率为 12%",
             "locator": "M2#1", "key_tokens": ["12%"]},
        ]
        _write_json(os.path.join(work, "material_index.json"), index)

        draft = "结果提示治疗有效，但本研究为非随机设计，随访失访率为 12%。[A:A1]"
        with open(os.path.join(out, "manuscript.md"), "w", encoding="utf-8") as fh:
            fh.write(draft)
        _write_json(os.path.join(work, "changes.json"), {"changes": [{
            "edit_id": "A1", "type": "remove_unfounded_doubt", "locator": "M2#1",
            "quote_before": "结果提示治疗有效，但必须强调，这或许只是偶然，且可能无法排除所有混杂因素。",
            "quote_after": "结果提示治疗有效，",
            "reason": "材料未报告混杂因素，删除无据疑虑",
            "material_locator": "M1#1", "material_quote": "未报告混杂因素",
        }]})
        res, _ = read_json(os.path.join(out, "result.json"))
        res["result"]["text"] = draft.replace("[A:A1]", "")
        _write_json(os.path.join(out, "result.json"), res)

        ev = validate_evidence(os.path.join(out, "manuscript.md"),
                               os.path.join(work, "material_index.json"), work)
        assert ev["ok"], ev["issues"]
        chk = check_consistency(os.path.join(out, "manuscript.md"),
                                os.path.join(work, "material_index.json"), work,
                                os.path.join(out, "result.json"))
        assert chk["ok"], chk["issues"]
        merged = merge_reports(os.path.join(out, "result.json"), work)
        assert merged["status"] == "complete", merged["status"]
        steps.append("validate_check_merge")

        empty_in = os.path.join(tmp, "empty")
        os.makedirs(empty_in)
        r2 = bootstrap_result(empty_in, os.path.join(tmp, "o2"), os.path.join(tmp, "w2"))
        assert r2["status"] == "insufficient_evidence", r2["status"]
        steps.append("empty_input")

        bad_in = os.path.join(tmp, "bad")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        r3 = bootstrap_result(bad_in, os.path.join(tmp, "o3"), os.path.join(tmp, "w3"))
        assert r3["status"] == "input_error", r3["status"]
        steps.append("bad_json")

        return {"ok": True, "steps": steps}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "steps": steps,
                "error": "{}: {}".format(type(exc).__name__, exc)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
