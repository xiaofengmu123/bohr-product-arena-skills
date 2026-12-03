#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 学术写作事实可追溯 Skill 的共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。职责：
- bootstrap_result: 前 3 分钟落盘 result.json 骨架 + 材料索引 + 材料文本抽取
- validate_evidence: 逐字校验 [S:]/[C:] 标记与材料文本
- check_consistency: 章节/图表/引用/结果一致性检查
- merge_reports: 合并 evidence/check 报告回 result.json
- selfcheck: 最小夹具全流程自检

不生成科研内容；只落盘、抽取、校验、合并。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

MAX_FILE_BYTES = 2 * 1024 * 1024       # 单材料文本读取上限
MAX_TEXT_CHARS = 500_000               # 每材料抽取文本保存上限
SUPPORTED_EXTS = {
    ".pdf", ".txt", ".md", ".rst", ".csv", ".tsv", ".json", ".jsonl",
    ".tex", ".html", ".xml", ".doc", ".docx", ".pptx", ".xlsx",
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".svg", ".eps",
}
SKIP_NAMES = {"case.json", "task.md", "result.json"}
BINARY_EXTS = {".doc", ".docx", ".pptx", ".xlsx", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".svg", ".eps"}

S_RE = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
C_RE = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")
C_DEF_RE = re.compile(r"^\s*\[([A-Za-z0-9_.\-]+)\]\s*(\S.*)?$", re.MULTILINE)
FIG_RE = re.compile(r"(?:^|[^\w])图\s*(\d+)|(?:^|[^\w])(?:Fig(?:ure)?\.?)\s*(\d+)", re.IGNORECASE)
TAB_RE = re.compile(r"(?:^|[^\w])表\s*(\d+)|(?:^|[^\w])(?:Table)\s*(\d+)", re.IGNORECASE)
UNCERTAIN_MARKERS = ["[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]", "[unknown]"]


def now_ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(step: str, note: str) -> dict:
    return {"ts": now_ts(), "step": step, "note": note}


def decode_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def read_text(path: str) -> tuple:
    """返回 (text_or_None, status)。status ∈ ok/truncated/missing/error。"""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "missing: %s" % exc
    if size > MAX_FILE_BYTES:
        try:
            with open(path, "rb") as fh:
                return decode_bytes(fh.read(MAX_FILE_BYTES)), "truncated"
        except OSError as exc:
            return None, "error: %s" % exc
    try:
        with open(path, "rb") as fh:
            return decode_bytes(fh.read()), "ok"
    except OSError as exc:
        return None, "error: %s" % exc


def normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def extract_pdf_text(path: str) -> str | None:
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", path, "-"],
            capture_output=True, timeout=60,
        )
        if proc.returncode == 0 and proc.stdout:
            return decode_bytes(proc.stdout)
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def extract_material_text(path: str, kind: str) -> tuple:
    """返回 (text_or_None, parse_status)。"""
    if kind in BINARY_EXTS:
        return None, "binary"
    if kind == ".pdf":
        txt = extract_pdf_text(path)
        if txt is None:
            return None, "unparsed"
        return txt[:MAX_TEXT_CHARS], "parsed"
    text, status = read_text(path)
    if text is None:
        return None, status
    return text[:MAX_TEXT_CHARS], status if status == "ok" else status


def load_json(path: str) -> tuple:
    """返回 (data_or_None, err_or_None)。"""
    text, status = read_text(path)
    if text is None:
        return None, "read failed: %s" % status
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad json: %s" % exc


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def discover_materials(input_dir: str):
    """扫描输入目录，返回材料文件列表（排除 case.json/task.md/result.json）。"""
    found = []
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in {"__pycache__", ".git"}]
        for name in sorted(files):
            if name.lower() in SKIP_NAMES:
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in SUPPORTED_EXTS:
                continue
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            found.append({"path": full, "rel": rel, "ext": ext})
    return found


def read_case(input_dir: str):
    """读 case.json；返回 (case, case_id, err)。"""
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        return None, "case", "missing case.json"
    case, err = load_json(case_path)
    if err:
        return None, "case", err
    cid = case.get("id") or case.get("case_id") or "case"
    return case, cid, None


def extract_contract_fields(case) -> list:
    oc = case.get("output_contract") if isinstance(case, dict) else None
    if isinstance(oc, dict):
        fields = [k for k in oc.keys() if k]
    elif isinstance(oc, list):
        fields = []
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                fields.append(item.get("name") or item.get("field") or item.get("key") or "")
        fields = [f for f in fields if f]
    else:
        fields = []
    return fields or ["deliverable", "fact_source_map", "version_limits"]


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    texts_dir = os.path.join(work_dir, "texts")
    os.makedirs(texts_dir, exist_ok=True)

    case, case_id, case_err = read_case(input_dir)
    report = {"ok": False, "case_id": case_id, "status": "partial"}

    if case_err:
        status = "input_error" if case_err != "missing case.json" else "insufficient_evidence"
        result = _empty_result(case_id, status, [])
        result["errors"] = [case_err]
        result["change_log"].append(log("init", "输入异常: %s" % case_err))
        write_json(os.path.join(output_dir, "result.json"), result)
        report.update({"ok": True, "status": status, "errors": [case_err]})
        return report

    fields = extract_contract_fields(case)
    materials = []
    for item in discover_materials(input_dir):
        text, pstatus = extract_material_text(item["path"], item["ext"])
        mid = "M%d" % (len(materials) + 1)
        if text is not None:
            with open(os.path.join(texts_dir, mid + ".txt"), "w", encoding="utf-8") as fh:
                fh.write(text)
        materials.append({
            "id": mid,
            "rel": item["rel"],
            "ext": item["ext"],
            "bytes": os.path.getsize(item["path"]),
            "parse_status": pstatus,
            "text_file": os.path.join("texts", mid + ".txt") if text is not None else None,
        })

    index = {
        "case_id": case_id,
        "created_ts": now_ts(),
        "materials": materials,
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
    }
    contract_meta = {"case_id": case_id, "fields": fields, "input_dir": input_dir}
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    result = _empty_result(case_id, "partial", fields)
    result["change_log"].append(log("init", "骨架落盘；材料 %d 个；deliverable 未产出" % len(materials)))
    if not materials:
        result["status"] = "insufficient_evidence"
        result["change_log"].append(log("init", "未发现可用材料"))
    write_json(os.path.join(output_dir, "result.json"), result)

    report.update({
        "ok": True,
        "status": result["status"],
        "materials": len(materials),
        "fields": fields,
    })
    return report


def _empty_result(case_id: str, status: str, fields: list) -> dict:
    result = {"case_id": case_id, "status": status}
    for f in fields:
        result[f] = None
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = [log("init", "partial 骨架")]
    return result


def _load_index(index_path: str) -> tuple:
    index, err = load_json(index_path)
    if err:
        return None, "无法读取材料索引: %s" % err
    if not isinstance(index, dict):
        return None, "材料索引不是 JSON 对象"
    return index, None


def _material_text(work_dir: str, material: dict) -> str | None:
    tf = material.get("text_file")
    if not tf:
        return None
    p = os.path.join(work_dir, tf)
    if not os.path.isfile(p):
        return None
    text, _ = read_text(p)
    return text


def validate_evidence(draft_path: str, index_path: str, work_dir: str) -> dict:
    draft, err = read_text(draft_path)
    if draft is None:
        return {"ok": False, "error": "无法读取稿件: %s" % err}
    index, err = _load_index(index_path)
    if err:
        return {"ok": False, "error": err}

    claims = {c.get("claim_id"): c for c in index.get("claims", []) if isinstance(c, dict)}
    citations = {c.get("key"): c for c in index.get("citations", []) if isinstance(c, dict)}
    mats = {m.get("id"): m for m in index.get("materials", []) if isinstance(m, dict)}
    mat_texts = {mid: _material_text(work_dir, m) for mid, m in mats.items()}

    referenced_s = sorted(set(S_RE.findall(draft)))
    referenced_c = sorted(set(C_RE.findall(draft)))
    defined_in_draft = sorted(set(C_DEF_RE.findall(draft)))

    dangling_claims = [s for s in referenced_s if s not in claims]
    dangling_citations = [c for c in referenced_c if c not in citations]
    undefined_citations = [c for c in referenced_c if c not in defined_in_draft]

    missing_trace, quote_not_found, quote_unverifiable, quote_ok = [], [], [], []
    for cid in sorted(claims):
        claim = claims[cid]
        loc = claim.get("locator") or ""
        quote = claim.get("quote") or ""
        if not loc or not quote or quote == "[无法解析]":
            missing_trace.append(cid)
            continue
        mat_id = claim.get("material_id")
        text = mat_texts.get(mat_id) if mat_id else None
        if text is None:
            quote_unverifiable.append({"claim_id": cid, "locator": loc})
            continue
        if normalize_ws(quote) in normalize_ws(text):
            quote_ok.append(cid)
        else:
            quote_not_found.append({"claim_id": cid, "locator": loc})

    unused_citations = sorted(set(citations) - set(referenced_c))

    report = {
        "ok": True,
        "referenced_claims": referenced_s,
        "referenced_citations": referenced_c,
        "dangling_claims": dangling_claims,
        "dangling_citations": dangling_citations,
        "undefined_citations": undefined_citations,
        "missing_trace": missing_trace,
        "quote_not_found": quote_not_found,
        "quote_unverifiable": quote_unverifiable,
        "unused_citations": unused_citations,
        "claim_count": len(claims),
        "quote_verified": len(quote_ok),
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


def _extract_numbers(text: str, regex) -> list:
    out = set()
    for m in regex.finditer(text):
        g = m.group(1) or m.group(2)
        if g:
            out.add(int(g))
    return sorted(out)


def check_consistency(draft_path: str, index_path: str | None, work_dir: str, result_path: str | None = None) -> dict:
    draft, err = read_text(draft_path)
    report = {
        "ok": True,
        "has_manuscript": draft is not None,
        "result_valid": False,
        "has_references_section": False,
        "figure_numbers": [],
        "table_numbers": [],
        "figure_gaps": [],
        "table_gaps": [],
        "uncertainty_markers": [],
        "sources_valid": None,
        "notes": [],
    }
    if draft is None:
        report["notes"].append("稿件缺失: %s" % err)
        report["ok"] = False
    else:
        report["figure_numbers"] = _extract_numbers(draft, FIG_RE)
        report["table_numbers"] = _extract_numbers(draft, TAB_RE)
        report["figure_gaps"] = _gaps(report["figure_numbers"])
        report["table_gaps"] = _gaps(report["table_numbers"])
        report["has_references_section"] = bool(
            re.search(r"(?i)^#+\s*(参考|参考文献|references|bibliography)", draft, re.MULTILINE)
            or C_DEF_RE.search(draft)
        )
        report["uncertainty_markers"] = sorted({mk for mk in UNCERTAIN_MARKERS if mk in draft})

    if result_path and os.path.isfile(result_path):
        result, jerr = load_json(result_path)
        report["result_valid"] = jerr is None and isinstance(result, dict)
        if not report["result_valid"]:
            report["notes"].append("result.json 非法: %s" % (jerr or "非对象"))
        report["sources_valid"] = _sources_valid(result, index_path)
    else:
        report["result_valid"] = False
        report["notes"].append("result.json 缺失")

    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


def _gaps(nums: list) -> list:
    if len(nums) < 2:
        return []
    return [n for n in range(min(nums), max(nums) + 1) if n not in set(nums)]


def _sources_valid(result: dict, index_path: str | None) -> bool | None:
    sources = result.get("sources")
    if not isinstance(sources, list):
        return None
    if index_path and os.path.isfile(index_path):
        index, err = load_json(index_path)
        if err is None:
            ids = {c.get("claim_id") for c in index.get("claims", [])}
            ids |= {c.get("key") for c in index.get("citations", [])}
            return all(isinstance(s, dict) and s.get("id") in ids for s in sources)
    return all(isinstance(s, dict) and s.get("id") for s in sources)


def merge_reports(result_path: str, work_dir: str) -> dict:
    result, err = load_json(result_path)
    if err:
        return {"ok": False, "error": "result.json 无法读取: %s" % err}

    ev, _ = load_json(os.path.join(work_dir, "evidence_report.json"))
    chk, _ = load_json(os.path.join(work_dir, "check_report.json"))
    ev = ev or {}
    chk = chk or {}

    # 回填 sources：优先保留已有 sources，缺失时从索引构造
    if not result.get("sources"):
        index, _ = load_json(os.path.join(work_dir, "material_index.json"))
        if index:
            sources = []
            for c in index.get("claims", []):
                sources.append({
                    "id": c.get("claim_id"),
                    "locator": c.get("locator") or "unknown",
                    "quote": c.get("quote") or "",
                    "type": "claim",
                })
            for c in index.get("citations", []):
                sources.append({
                    "id": c.get("key"),
                    "locator": c.get("locator") or "unknown",
                    "ref": "%s %s" % (c.get("authors") or "unknown", c.get("year") or "unknown"),
                    "type": "citation",
                })
            result["sources"] = sources

    uncertainties = list(result.get("uncertainty") or [])
    def _add_u(kind, item):
        entry = {"kind": kind, "item": item}
        if entry not in uncertainties:
            uncertainties.append(entry)

    for cid in ev.get("dangling_claims", []) or []:
        _add_u("dangling_claim", cid)
    for cid in ev.get("dangling_citations", []) or []:
        _add_u("dangling_citation", cid)
    for cid in ev.get("undefined_citations", []) or []:
        _add_u("undefined_citation", cid)
    for cid in ev.get("missing_trace", []) or []:
        _add_u("missing_trace", cid)
    for item in ev.get("quote_not_found", []) or []:
        _add_u("quote_not_found", item)
    for item in ev.get("quote_unverifiable", []) or []:
        _add_u("quote_unverifiable", item)
    for cid in ev.get("unused_citations", []) or []:
        _add_u("unused_citation", cid)
    for item in chk.get("notes", []) or []:
        _add_u("check", item)
    result["uncertainty"] = uncertainties

    # 状态：缺输入/坏输入已在 init 处理；此处按复核结果诚实定档
    out_dir = os.path.dirname(os.path.abspath(result_path))
    reports_present = bool(ev) and bool(chk)
    manuscript_candidates = []
    for cand in (result.get("deliverable"), result.get("fact_source_map")):
        if isinstance(cand, str):
            manuscript_candidates.append(os.path.join(out_dir, cand))
            manuscript_candidates.append(os.path.join(out_dir, os.path.basename(cand)))
    manuscript_candidates.append(os.path.join(out_dir, "manuscript.md"))
    manuscript_candidates.append(os.path.join(out_dir, "output", "manuscript.md"))
    has_manuscript = any(os.path.isfile(p) for p in manuscript_candidates)

    if not has_manuscript:
        _add_u("check", "deliverable 稿件文件未找到")
    if not reports_present:
        _add_u("check", "evidence/check 报告缺失，未完成复核")

    clean = (
        reports_present
        and not ev.get("dangling_claims") and not ev.get("dangling_citations")
        and not ev.get("undefined_citations") and not ev.get("missing_trace")
        and not ev.get("quote_not_found")
        and has_manuscript
    )
    if result.get("status") not in {"input_error", "insufficient_evidence", "failed"}:
        result["status"] = "complete" if clean else "partial"
    if not result.get("deliverable"):
        result["deliverable"] = "output/manuscript.md"

    result["change_log"] = (result.get("change_log") or []) + [log("merge", "复核报告已合并；status=%s" % result["status"])]
    write_json(result_path, result)
    return {"ok": True, "status": result["status"]}


def selfcheck() -> dict:
    """最小夹具自检：临时目录内跑 init/evidence/check/merge + 空输入/坏 JSON。"""
    import tempfile
    import shutil

    base = tempfile.mkdtemp(prefix="facttrace_selfcheck_")
    checks = []
    try:
        for scenario in ("full", "empty", "badjson"):
            root = os.path.join(base, scenario)
            inp, out, work = os.path.join(root, "input"), os.path.join(root, "output"), os.path.join(root, "work")
            os.makedirs(inp, exist_ok=True)
            os.makedirs(os.path.join(inp, "materials"), exist_ok=True)

            if scenario == "full":
                with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
                    json.dump({"id": "case-test", "output_contract": ["deliverable", "fact_source_map"]}, fh)
                with open(os.path.join(inp, "materials", "exp1.txt"), "w", encoding="utf-8") as fh:
                    fh.write("n=42, p<0.01, mean=3.7 s.")
                with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
                    fh.write("# task")
            elif scenario == "badjson":
                with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
                    fh.write("{ not json")
            # empty: 无 case.json

            rep = bootstrap_result(inp, out, work)
            assert rep["ok"], "bootstrap failed in %s" % scenario
            r, err = load_json(os.path.join(out, "result.json"))
            assert r and "case_id" in r and "status" in r, "result 非法: %s" % err
            checks.append("%s:status=%s" % (scenario, r["status"]))

        # full 场景：写稿件+索引后跑 evidence/check/merge
        inp, out, work = os.path.join(base, "full", "input"), os.path.join(base, "full", "output"), os.path.join(base, "full", "work")
        draft = "# 标题\n\n正文结果 n=42 [S:S1]，p<0.01 [S:S1]。\n\n## 参考文献\n\n[C1] Doe J. T. 2024.\n"
        with open(os.path.join(out, "manuscript.md"), "w", encoding="utf-8") as fh:
            fh.write(draft)
        index = {
            "case_id": "case-test",
            "materials": [{"id": "M1", "rel": "materials/exp1.txt", "text_file": "texts/M1.txt", "parse_status": "parsed"}],
            "claims": [{"claim_id": "S1", "material_id": "M1", "locator": "materials/exp1.txt", "quote": "n=42, p<0.01"}],
            "citations": [{"key": "C1", "authors": "Doe J", "year": "2024", "locator": "materials/exp1.txt"}],
        }
        write_json(os.path.join(work, "material_index.json"), index)
        result = {"case_id": "case-test", "deliverable": "output/manuscript.md", "status": "partial", "sources": [], "uncertainty": [], "pending_human": [], "change_log": []}
        write_json(os.path.join(out, "result.json"), result)

        ev = validate_evidence(os.path.join(out, "manuscript.md"), os.path.join(work, "material_index.json"), work)
        assert ev["quote_verified"] == 1, "逐字校验失败: %s" % ev
        assert not ev["dangling_claims"], "存在悬空 claim"
        chk = check_consistency(os.path.join(out, "manuscript.md"), os.path.join(work, "material_index.json"), work, os.path.join(out, "result.json"))
        assert chk["has_references_section"], "参考文献区未识别"
        mrep = merge_reports(os.path.join(out, "result.json"), work)
        assert mrep["status"] == "complete", "应判定 complete: %s" % mrep
        checks.append("full:evidence+merge=ok")
    except AssertionError as exc:
        return {"ok": False, "checks": checks, "error": str(exc)}
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return {"ok": True, "checks": checks}
