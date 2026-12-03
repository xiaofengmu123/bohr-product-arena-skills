#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — de-hedge-revision Skill 共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。本模块只做骨架落盘、证据溯源校验、
一致性检查、报告合并与最小自检，不生成任何科研内容。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile

MAX_FILE_BYTES = 2_000_000
PENDING_MARKERS = ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]")
REV_MARK = re.compile(r"\[R:([A-Za-z0-9_.\-]+)\]")
INLINE_MARK = re.compile(r"\[[ER]:[A-Za-z0-9_.\-]*\]")


def now_ts() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _write_json(path: str, obj: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def read_text(path: str) -> str:
    with open(path, "rb") as f:
        data = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path: str):
    return json.loads(read_text(path))


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_files(root: str):
    if not os.path.isdir(root):
        return
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in sorted(filenames):
                yield os.path.join(dirpath, fn)
    except OSError:
        return


def discover_input(input_dir: str) -> dict:
    case_json, task_md, materials = None, None, []
    for p in iter_files(input_dir):
        base = os.path.basename(p).lower()
        if base == "case.json" and case_json is None:
            case_json = p
        elif base == "task.md" and task_md is None:
            task_md = p
        else:
            materials.append(p)
    return {"case_json": case_json, "task_md": task_md, "materials": materials}


def build_material_index(input_dir: str) -> dict:
    disc = discover_input(input_dir)
    files = []

    def add(p: str, role: str) -> None:
        rel = os.path.relpath(p, input_dir).replace(os.sep, "/")
        size = os.path.getsize(p)
        if size > MAX_FILE_BYTES:
            files.append({"path": rel, "abspath": p, "role": role, "size": size,
                          "sha256": None, "status": "skipped_too_large",
                          "text": None, "parse_error": "超过单文件大小上限"})
            return
        try:
            text = read_text(p)
            status, err = "parsed", None
        except OSError as e:
            text, status, err = None, "unreadable", str(e)
        files.append({"path": rel, "abspath": p, "role": role, "size": size,
                      "sha256": sha256(p), "status": status, "text": text,
                      "parse_error": err})

    if disc["case_json"]:
        add(disc["case_json"], "case")
    if disc["task_md"]:
        add(disc["task_md"], "task")
    for p in disc["materials"]:
        add(p, "material")
    return {"files": files, "claims": [], "conflicts": [], "gaps": []}


def _contract_keys(case_data: dict) -> list:
    contract = case_data.get("output_contract")
    if isinstance(contract, dict):
        return list(contract.keys())
    return []


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    index = build_material_index(input_dir)
    disc = discover_input(input_dir)

    case_data, case_error = {}, None
    if disc["case_json"]:
        try:
            case_data = load_json(disc["case_json"])
        except Exception as e:  # 坏 JSON/坏编码都降级，不崩溃
            case_error = f"{type(e).__name__}: {e}"

    case_id = (case_data.get("id") or case_data.get("case_id")
               or case_data.get("caseId")
               or os.path.basename(os.path.abspath(input_dir).rstrip(os.sep))
               or "unknown")

    result = {
        "case_id": case_id,
        "status": "partial",
        "result": {"text": None, "revision_notes": None, "format": "markdown"},
        "evidence": {"schema_version": "2.0.0", "items": [], "verification": {}},
        "uncertainties": [],
        "sources": [{"path": f["path"], "role": f["role"], "sha256": f["sha256"],
                     "status": f["status"], "parse_error": f["parse_error"]}
                    for f in index["files"]],
        "change_log": [{"ts": now_ts(), "step": "init",
                        "note": "落盘 partial 骨架与材料索引"}],
        "errors": [],
        "degradations": [],
    }
    # 题面 output_contract 的键原样回填（缺值 null，不改名不删键）
    for k in _contract_keys(case_data):
        if k not in result:
            result[k] = None

    if case_error:
        result["status"] = "input_error"
        result["errors"].append({"kind": "case_parse", "detail": case_error})
    elif not disc["case_json"]:
        result["status"] = "insufficient_evidence"
        result["degradations"].append(
            {"kind": "missing_case", "detail": "未发现 /input/case.json"})
    elif not any(f.get("role") == "material" and f.get("status") == "parsed"
                 for f in index["files"]):
        result["status"] = "insufficient_evidence"
        result["degradations"].append(
            {"kind": "missing_material", "detail": "无可解析的科研材料"})

    _write_json(os.path.join(work_dir, "material_index.json"), index)
    _write_json(os.path.join(work_dir, "contract_meta.json"),
                {"case_id": case_id, "output_contract": case_data.get("output_contract"),
                 "contract_keys": _contract_keys(case_data),
                 "case_error": case_error})
    _write_json(os.path.join(output_dir, "result.json"), result)
    return result


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip())


def _corpus(work_dir: str) -> list:
    idx_path = os.path.join(work_dir, "material_index.json")
    if not os.path.exists(idx_path):
        return []
    try:
        idx = load_json(idx_path)
    except Exception:
        return []
    return [f.get("text") or "" for f in idx.get("files", []) if f.get("text")]


def validate_evidence(result_path: str, work_dir: str) -> dict:
    issues = []
    try:
        r = load_json(result_path)
    except Exception as e:
        report = {"ok": False, "issues": [f"result.json 不可解析: {e}"],
                  "checked_items": 0}
        _write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report

    items = (r.get("evidence") or {}).get("items") or []
    corpus = _corpus(work_dir)
    ids = set()

    if not items:
        issues.append("evidence.items 为空")
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            issues.append(f"items[{i}] 非对象")
            continue
        for k in ("id", "kind", "decision", "locator", "quote"):
            if not it.get(k):
                issues.append(f"items[{i}] 缺字段 {k}")
        iid = it.get("id")
        if iid in ids:
            issues.append(f"证据项 id 重复: {iid}")
        if iid:
            ids.add(iid)
        basis = it.get("basis_kind") or ""
        q = (it.get("quote") or "").strip()
        if basis == "not_reported":
            if not it.get("basis_locator"):
                issues.append(f"{iid}: not_reported 缺 basis_locator")
            if not (it.get("rationale") or "").strip():
                issues.append(f"{iid}: not_reported 缺 rationale 说明")
        else:
            if q and corpus and not any(_norm(q) in _norm(t) for t in corpus):
                issues.append(f"{iid}: quote 未在材料中逐字匹配")
            if basis == "reported" and not (it.get("basis_quote") or "").strip():
                issues.append(f"{iid}: reported 缺 basis_quote")

    notes = (r.get("result") or {}).get("revision_notes") or ""
    dangling = set(REV_MARK.findall(notes)) - ids
    if dangling:
        issues.append(f"revision_notes 悬空标记: {sorted(dangling)}")

    text = (r.get("result") or {}).get("text") or ""
    if INLINE_MARK.search(text):
        issues.append("result.text 含内联 [E:]/[R:] 标记，正文应保持干净")

    report = {"ok": not issues, "issues": issues, "checked_items": len(items)}
    _write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


def check_consistency(result_path: str, work_dir: str) -> dict:
    issues = []
    try:
        r = load_json(result_path)
    except Exception as e:
        report = {"ok": False, "issues": [f"result.json 不可解析: {e}"]}
        _write_json(os.path.join(work_dir, "check_report.json"), report)
        return report

    text = (r.get("result") or {}).get("text") or ""
    notes = (r.get("result") or {}).get("revision_notes") or ""

    if not text.strip():
        issues.append("result.text 为空")
    elif len(text.strip()) < 100:
        issues.append("result.text 疑似过短，需确认是完整修订稿而非提纲")
    lines = [l for l in text.splitlines() if l.strip()]
    if lines:
        bullet = sum(1 for l in lines if re.match(r"^\s*([-*+]|\d+[.)])\s+", l))
        if bullet / len(lines) > 0.7:
            issues.append("result.text 以列表/提纲为主，需确认是完整章节稿")

    items = (r.get("evidence") or {}).get("items") or []
    for it in items:
        kind, dec, iid = it.get("kind"), it.get("decision"), it.get("id")
        if kind == "negative_result" and dec != "keep":
            issues.append(f"{iid}: 阴性结果被改动/删除")
        if kind == "out_of_scope" and dec != "keep":
            issues.append(f"{iid}: 授权范围外文本被改动")
        if kind == "supported_limit" and dec == "remove":
            issues.append(f"{iid}: 必要限定被删除")

    if any(mk in (text + "\n" + notes) for mk in PENDING_MARKERS) and not (r.get("uncertainties") or []):
        issues.append("正文/说明含待确认类标记，但 uncertainties 为空")

    if r.get("status") == "complete" and issues:
        issues.append("status=complete 与上述问题冲突，状态虚标")

    report = {"ok": not issues, "issues": issues}
    _write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


def _load_or_none(path: str):
    if not os.path.exists(path):
        return None
    try:
        return load_json(path)
    except Exception:
        return None


def merge_reports(result_path: str, work_dir: str) -> dict:
    r = load_json(result_path)
    ev = _load_or_none(os.path.join(work_dir, "evidence_report.json"))
    ck = _load_or_none(os.path.join(work_dir, "check_report.json"))

    evidence = r.setdefault("evidence", {})
    evidence.setdefault("verification", {})
    evidence["verification"]["evidence"] = ev
    evidence["verification"]["check"] = ck

    idx = _load_or_none(os.path.join(work_dir, "material_index.json"))
    if idx:
        r["sources"] = [{"path": f.get("path"), "role": f.get("role"),
                         "sha256": f.get("sha256"), "status": f.get("status")}
                        for f in idx.get("files", [])]

    text_ok = bool((r.get("result") or {}).get("text") and
                   (r["result"]["text"] or "").strip())
    ev_ok = bool(ev and ev.get("ok"))
    ck_ok = bool(ck and ck.get("ok"))
    blocking = [u for u in (r.get("uncertainties") or []) if u.get("blocking")]
    if text_ok and ev_ok and ck_ok and not blocking:
        r["status"] = "complete"
    elif r.get("status") not in ("insufficient_evidence", "input_error", "failed"):
        r["status"] = "partial"

    r.setdefault("change_log", []).append(
        {"ts": now_ts(), "step": "merge", "note": f"合并 evidence/check 报告，状态={r['status']}"})
    _write_json(result_path, r)
    return r


# ---------------- selfcheck 夹具 ----------------

def _fixture_result() -> dict:
    text = (
        "The intervention reduced the outcome (p=0.03) in a non-randomized "
        "pre-post comparison of 41 participants. The observed improvement was "
        "consistent with the study record and remained in the same direction "
        "across the sensitivity checks that the study actually reported. The "
        "subgroup analysis was not significant, and this negative result is "
        "retained as reported by the study."
    )
    return {
        "case_id": "C01", "status": "partial",
        "result": {
            "text": text,
            "revision_notes": "R01: appeared to reduce 改为 reduced，依据研究记录显著结果。R02: 保留阴性结果。",
            "format": "markdown",
        },
        "evidence": {
            "schema_version": "2.0.0",
            "items": [
                {"id": "R01", "kind": "vague_hedge", "decision": "rephrase",
                 "locator": "materials/manuscript.md",
                 "quote": "appeared to reduce the outcome",
                 "revised": "reduced the outcome",
                 "basis_kind": "reported",
                 "basis_locator": "materials/study_record.md",
                 "basis_quote": "结局指标在干预后显著改善（p=0.03）",
                 "rationale": "材料报告显著效应，按证据强度去掉空泛退让。"},
                {"id": "R02", "kind": "negative_result", "decision": "keep",
                 "locator": "materials/manuscript.md",
                 "quote": "was not significant",
                 "revised": "was not significant",
                 "basis_kind": "reported",
                 "basis_locator": "materials/study_record.md",
                 "basis_quote": "亚组分析无显著差异",
                 "rationale": "阴性结果忠实保留。"},
            ],
            "verification": {},
        },
        "uncertainties": [], "sources": [], "change_log": [],
        "errors": [], "degradations": [],
    }


def _write_fixture(root: str, good: bool = True) -> tuple:
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write('{"id": "C01", "output_contract": {"deliverable": "revised_discussion"}}\n' if good else '{bad json')
    with open(os.path.join(inp, "materials", "study_record.md"), "w", encoding="utf-8") as f:
        f.write("设计：非随机前后对照，干预组 n=41。\n"
                "结局指标在干预后显著改善（p=0.03）。\n"
                "亚组分析无显著差异。\n")
    with open(os.path.join(inp, "materials", "manuscript.md"), "w", encoding="utf-8") as f:
        f.write("The intervention appeared to reduce the outcome, and this finding "
                "may not generalize to all populations. The subgroup analysis was not significant.\n")
    return inp, out, work


def selfcheck() -> dict:
    scenarios = []
    base = tempfile.mkdtemp(prefix="dehedge_selftest_")
    try:
        # 1) 空输入目录 → insufficient_evidence
        d = os.path.join(base, "empty")
        os.makedirs(os.path.join(d, "input"))
        res = bootstrap_result(os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work"))
        ok1 = res["status"] == "insufficient_evidence"
        scenarios.append({"name": "empty_input", "ok": ok1})

        # 2) 坏 JSON case.json → input_error，不崩溃
        d = os.path.join(base, "badjson")
        inp, out, work = _write_fixture(d, good=False)
        res = bootstrap_result(inp, out, work)
        ok2 = res["status"] == "input_error" and bool(res["errors"])
        scenarios.append({"name": "bad_json", "ok": ok2})

        # 3) 好夹具全流程：bootstrap → evidence → check 全通过
        d = os.path.join(base, "good")
        inp, out, work = _write_fixture(d)
        bootstrap_result(inp, out, work)
        _write_json(os.path.join(out, "result.json"), _fixture_result())
        ev = validate_evidence(os.path.join(out, "result.json"), work)
        ck = check_consistency(os.path.join(out, "result.json"), work)
        ok3 = ev["ok"] and ck["ok"]
        scenarios.append({"name": "good_fixture", "ok": ok3})

        # 4) 悬空 [R:] 标记 → evidence 不通过
        d = os.path.join(base, "dangling")
        inp, out, work = _write_fixture(d)
        bootstrap_result(inp, out, work)
        fr = _fixture_result()
        fr["result"]["revision_notes"] += " [R:NOPE]"
        _write_json(os.path.join(out, "result.json"), fr)
        ev = validate_evidence(os.path.join(out, "result.json"), work)
        ok4 = not ev["ok"]
        scenarios.append({"name": "dangling_marker", "ok": ok4})

        # 5) 误删阴性结果 → check 不通过
        d = os.path.join(base, "negative")
        inp, out, work = _write_fixture(d)
        bootstrap_result(inp, out, work)
        fr = _fixture_result()
        fr["evidence"]["items"][1]["decision"] = "remove"
        _write_json(os.path.join(out, "result.json"), fr)
        ck = check_consistency(os.path.join(out, "result.json"), work)
        ok5 = not ck["ok"]
        scenarios.append({"name": "negative_result_removed", "ok": ok5})
    finally:
        shutil.rmtree(base, ignore_errors=True)

    passed = sum(1 for s in scenarios if s["ok"])
    return {"ok": passed == len(scenarios), "passed": passed,
            "total": len(scenarios), "scenarios": scenarios}
