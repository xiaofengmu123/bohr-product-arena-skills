#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 去冗余防御性表达 Skill 的共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。本模块不生成科研内容，
只负责：输入发现、result.json 骨架落盘、证据溯源校验、一致性检查、报告合并与自检。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile

SCHEMA_VERSION = "1.1.0"

REV_CATEGORIES = {
    "unsupported_doubt", "overclaim_retract", "vague_hedge",
    "supported_limit", "negative_result", "faithful_translation",
    "out_of_scope", "kept", "rephrase",
}
VALID_DECISIONS = {"keep", "rephrase", "remove", "add_limit"}
VALID_STATUS = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}
VALID_BASIS_KIND = {"reported", "not_reported", "conflict", "inferred"}

RE_RMARK = re.compile(r"\[R:([A-Za-z0-9_.\-]+)\]")
RE_EMARK = re.compile(r"\[E:([A-Za-z0-9_.\-]+)\]")
RE_WS = re.compile(r"\s+")


def now_ts():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _normalize(s):
    return RE_WS.sub("", s or "")


def safe_read_text(path):
    """按 utf-8-sig/utf-8/gb18030 顺序解码，容错 BOM 与坏编码，绝不抛异常。"""
    if not path or not os.path.exists(path):
        return None, "missing file: %s" % path
    try:
        raw = open(path, "rb").read()
    except Exception as exc:  # noqa: BLE001
        return None, "read error: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc), None
        except Exception:  # noqa: BLE001
            continue
    return raw.decode("utf-8", errors="replace"), "fallback decode"


def safe_read_json(path):
    text, err = safe_read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, "bad json: %s" % exc


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def sha256_file(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except Exception:  # noqa: BLE001
        return None


def walk_files(root):
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            out.append(os.path.join(dirpath, name))
    return sorted(out)


def discover_inputs(input_dir):
    """扫描输入目录，不假设固定文件名；返回 case/task/materials 的发现结果。"""
    base = os.path.abspath(input_dir) if input_dir else os.path.abspath("/input")
    files = []
    if os.path.isdir(base):
        files = [f for f in walk_files(base) if not os.path.basename(f).startswith(".")]
    case_path, task_path = None, None
    materials, others = [], []
    for f in files:
        bn = os.path.basename(f).lower()
        rel = os.path.relpath(f, base)
        first = rel.split(os.sep)[0].lower()
        if bn == "case.json":
            case_path = f
        elif bn in ("task.md", "task.txt", "task.json"):
            task_path = f
        elif first == "materials" or "material" in bn or "材料" in bn:
            materials.append(f)
        else:
            others.append(f)
    if case_path is None:
        for f in files:
            bn = os.path.basename(f).lower()
            if os.path.dirname(f) == base and bn.endswith(".json") and "result" not in bn:
                case_path = f
                break
    return {
        "base": base,
        "files": files,
        "case": case_path,
        "task": task_path,
        "materials": materials,
        "others": others,
    }


def extract_case_id(disco):
    case_path = disco.get("case")
    if case_path:
        data, err = safe_read_json(case_path)
        if not err and isinstance(data, dict):
            for key in ("case_id", "caseId", "id"):
                val = data.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    base = disco.get("base", "")
    name = os.path.basename(base.rstrip("/\\"))
    return name or "unknown"


def extract_output_contract(case_path):
    """从 case.json 提取 output_contract 字段名；缺失时用任务固定契约。"""
    data, err = safe_read_json(case_path)
    if err or not isinstance(data, dict):
        return ["result", "evidence", "uncertainties"]
    oc = data.get("output_contract")
    if isinstance(oc, dict):
        return list(oc.keys())
    if isinstance(oc, list):
        return [str(x) for x in oc if isinstance(x, (str, int))]
    return ["result", "evidence", "uncertainties"]


def guess_role(path):
    bn = os.path.basename(path).lower()
    if any(k in bn for k in ("manuscript", "draft", "discussion", "原稿", "稿件", "正文")):
        return "manuscript"
    if any(k in bn for k in ("record", "study_record", "研究记录", "记录", "note", "protocol", "数据")):
        return "study_record"
    if any(k in bn for k in ("edit", "brief", "requirement", "编辑", "要求", "instruction", "brief")):
        return "edit_brief"
    return "material"


def _material_entry(path, base, role):
    text, err = safe_read_text(path)
    return {
        "path": os.path.relpath(path, base).replace(os.sep, "/"),
        "abspath": os.path.abspath(path),
        "role": role,
        "size": os.path.getsize(path) if os.path.exists(path) else 0,
        "sha256": sha256_file(path),
        "status": "parsed" if (text is not None and len(text.strip()) > 0) else "unparsed",
        "parse_error": err if err else None,
    }


def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：落盘 result.json 骨架 + material_index.json + contract_meta.json。"""
    input_dir = input_dir or "/input"
    output_dir = output_dir or "/app/output"
    work_dir = work_dir or "/app/work"
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    report = {"ts": now_ts(), "errors": [], "degradations": [], "wrote": [], "status": "partial"}
    disco = discover_inputs(input_dir)
    case_id = extract_case_id(disco)
    contract_fields = extract_output_contract(disco.get("case"))

    materials = []
    for p in disco.get("materials", []):
        materials.append(_material_entry(p, disco["base"], guess_role(p)))
    for p in disco.get("others", []):
        materials.append(_material_entry(p, disco["base"], guess_role(p)))
    if disco.get("case"):
        materials.insert(0, _material_entry(disco["case"], disco["base"], "case"))
    if disco.get("task"):
        materials.insert(1, _material_entry(disco["task"], disco["base"], "task"))

    # 坏 case.json / task.md 如实记录，不崩溃
    if disco.get("case"):
        _d, err = safe_read_json(disco["case"])
        if err:
            report["degradations"].append("case.json %s" % err)
    if disco.get("task"):
        _t, terr = safe_read_text(disco["task"])
        if terr:
            report["degradations"].append("task.md %s" % terr)

    has_materials = any(m["status"] == "parsed" and m["role"] not in ("case", "task") for m in materials)
    if not disco["files"]:
        report["degradations"].append("empty input directory")
        report["status"] = "insufficient_evidence"
    elif not has_materials:
        report["degradations"].append("no parsed materials")
        report["status"] = "insufficient_evidence"

    index = {
        "case_id": case_id,
        "schema_version": SCHEMA_VERSION,
        "materials": materials,
        "claims": [],
        "revisions": [],
        "conflicts": [],
        "gaps": [],
    }

    result = {
        "case_id": case_id,
        "status": report["status"],
        "result": {"text": None, "revision_notes": None, "format": "markdown"},
        "evidence": {"map": [], "revisions": [], "verification": {}, "schema_version": SCHEMA_VERSION},
        "uncertainties": [],
        "sources": materials,
        "change_log": [
            {"ts": now_ts(), "step": "init", "note": "落盘 result.json 骨架（status=%s）" % report["status"]}
        ],
        "errors": report["errors"],
        "degradations": report["degradations"],
    }
    # 把题目 output_contract 的未知键原样保留（缺值 null）
    for key in contract_fields:
        result.setdefault(key, None)

    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(
        os.path.join(work_dir, "contract_meta.json"),
        {"case_id": case_id, "output_contract_fields": contract_fields, "discovered": disco},
    )
    write_json(os.path.join(output_dir, "result.json"), result)
    report["wrote"] = [
        os.path.join(work_dir, "material_index.json"),
        os.path.join(work_dir, "contract_meta.json"),
        os.path.join(output_dir, "result.json"),
    ]
    report["case_id"] = case_id
    return report


def _iter_material_text(index):
    for m in (index or {}).get("materials", []) or []:
        path = m.get("abspath")
        if not path:
            continue
        text, err = safe_read_text(path)
        if err is None and text:
            yield m, text


def quote_verified(quote, index):
    """quote 需出现在某份材料原文（规范化去空白后子串匹配）；过短或无法解析时宽松放行。"""
    q = _normalize(quote)
    if len(q) < 4:
        return True
    for _m, text in _iter_material_text(index):
        if q in _normalize(text):
            return True
    return False


def validate_evidence(result_path, work_dir):
    """Step 3a：校验 [R:]/[E:] 标记、locator+quote、双向依据与 quote 真实性。"""
    work_dir = work_dir or "/app/work"
    result, err = safe_read_json(result_path)
    if err:
        rep = {"ok": False, "error": err, "dangling": [], "missing_fields": [], "quote_unverified": [], "stats": {}}
        write_json(os.path.join(work_dir, "evidence_report.json"), rep)
        return rep

    index, _ierr = safe_read_json(os.path.join(work_dir, "material_index.json"))
    rep = {"ok": True, "dangling": [], "missing_fields": [], "quote_unverified": [], "warnings": [], "stats": {}}

    res = result.get("result") or {}
    text = res.get("text") or ""
    notes = res.get("revision_notes") or ""
    ev = result.get("evidence") or {}
    revisions = ev.get("revisions") or []
    claims = ev.get("map") or []
    rev_ids = {r.get("rev_id") for r in revisions if isinstance(r, dict)}
    claim_ids = {c.get("claim_id") for c in claims if isinstance(c, dict)}

    for m in RE_RMARK.findall(notes):
        if m not in rev_ids:
            rep["dangling"].append({"marker": "R:" + m, "in": "revision_notes"})
            rep["ok"] = False
    for m in RE_EMARK.findall(text + notes):
        if m not in claim_ids:
            rep["dangling"].append({"marker": "E:" + m, "in": "text"})
            rep["ok"] = False

    for r in revisions:
        if not isinstance(r, dict):
            continue
        rid = r.get("rev_id")
        for field in ("rev_id", "locator", "original_quote", "category", "decision", "rationale"):
            if not r.get(field):
                rep["missing_fields"].append({"rev_id": rid, "field": field})
                rep["ok"] = False
        if r.get("category") and r["category"] not in REV_CATEGORIES:
            rep["warnings"].append({"rev_id": rid, "msg": "unknown category %s" % r["category"]})
        if r.get("decision") and r["decision"] not in VALID_DECISIONS:
            rep["warnings"].append({"rev_id": rid, "msg": "unknown decision %s" % r["decision"]})
        basis_kind = r.get("basis_kind") or "reported"
        if basis_kind not in VALID_BASIS_KIND:
            rep["warnings"].append({"rev_id": rid, "msg": "unknown basis_kind %s" % basis_kind})
        if basis_kind != "not_reported":
            if not r.get("basis_locator") or not r.get("basis_quote"):
                rep["missing_fields"].append({"rev_id": rid, "field": "basis_locator/basis_quote"})
                rep["ok"] = False
        elif not r.get("basis_locator"):
            rep["missing_fields"].append({"rev_id": rid, "field": "basis_locator(for not_reported)"})
            rep["ok"] = False
        if r.get("decision") == "remove" and not r.get("basis_locator"):
            rep["missing_fields"].append({"rev_id": rid, "field": "basis_locator(for remove)"})
            rep["ok"] = False
        if r.get("basis_quote") and not quote_verified(r["basis_quote"], index):
            rep["quote_unverified"].append({"rev_id": rid, "field": "basis_quote", "quote": r["basis_quote"][:80]})

    for c in claims:
        if not isinstance(c, dict):
            continue
        cid = c.get("claim_id")
        for field in ("claim_id", "locator", "quote"):
            if not c.get(field):
                rep["missing_fields"].append({"claim_id": cid, "field": field})
                rep["ok"] = False
        if c.get("quote") and not quote_verified(c["quote"], index):
            rep["quote_unverified"].append({"claim_id": cid, "field": "quote", "quote": c["quote"][:80]})

    rep["stats"] = {
        "claims": len(claims),
        "revisions": len(revisions),
        "dangling": len(rep["dangling"]),
        "missing_fields": len(rep["missing_fields"]),
        "quote_unverified": len(rep["quote_unverified"]),
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), rep)
    return rep


def check_consistency(result_path, work_dir):
    """Step 3b：正文完整性、阴性结果/必要限定未误删、边界保护与收口检查。"""
    work_dir = work_dir or "/app/work"
    result, err = safe_read_json(result_path)
    if err:
        rep = {"ok": False, "errors": [err], "checks": []}
        write_json(os.path.join(work_dir, "check_report.json"), rep)
        return rep

    checks = []
    ok = True

    def add(cond, msg):
        nonlocal ok
        checks.append({"pass": bool(cond), "msg": msg})
        if not cond:
            ok = False
        return bool(cond)

    res = result.get("result") or {}
    text = res.get("text")
    add(isinstance(text, str) and len(text.strip()) > 20, "result.text 为完整修订正文（>20 字符）")
    if isinstance(text, str) and RE_EMARK.search(text):
        add(False, "result.text 应保持干净，不应含 [E:] 内联标记")
    if isinstance(text, str) and RE_RMARK.search(text):
        add(False, "result.text 不应含 [R:] 内联标记，[R:] 只放 revision_notes")
    add(result.get("status") in VALID_STATUS, "status 合法且与完成度一致")
    add(isinstance(result.get("change_log"), list) and len(result.get("change_log", [])) > 0, "change_log 非空")
    add(isinstance(result.get("sources"), list) and len(result.get("sources", [])) > 0, "sources 非空")
    add(isinstance(res.get("revision_notes"), str) and len(res.get("revision_notes", "").strip()) > 0, "revision_notes 非空")

    ev = result.get("evidence") or {}
    add(isinstance(ev.get("map"), list), "evidence.map 存在")
    add(isinstance(ev.get("revisions"), list), "evidence.revisions 存在")
    for r in (ev.get("revisions") or []):
        if isinstance(r, dict) and r.get("category") == "negative_result" and r.get("decision") == "remove":
            add(False, "阴性结果不可删除：%s" % r.get("rev_id"))
    for r in (ev.get("revisions") or []):
        if isinstance(r, dict) and r.get("category") == "out_of_scope" and r.get("decision") != "keep":
            add(False, "授权范围外文本应保留：%s" % r.get("rev_id"))

    rep = {"ok": ok, "checks": checks}
    write_json(os.path.join(work_dir, "check_report.json"), rep)
    return rep


def merge_reports(result_path, work_dir):
    """Step 4：合并 evidence/check 报告，自动回填 status/sources/verification。"""
    work_dir = work_dir or "/app/work"
    result, err = safe_read_json(result_path)
    if err:
        return {"ok": False, "error": err}

    ev_rep, ev_err = safe_read_json(os.path.join(work_dir, "evidence_report.json"))
    chk_rep, chk_err = safe_read_json(os.path.join(work_dir, "check_report.json"))
    index, _ierr = safe_read_json(os.path.join(work_dir, "material_index.json"))

    ev = result.setdefault("evidence", {})
    ev["verification"] = {
        "evidence": ev_rep if ev_err is None else {"error": ev_err},
        "check": chk_rep if chk_err is None else {"error": chk_err},
    }
    result.setdefault("uncertainties", [])
    result.setdefault("sources", (index or {}).get("materials", []) or [])
    cl = result.setdefault("change_log", [])
    cl.append({"ts": now_ts(), "step": "merge", "note": "合并 evidence/check 报告"})

    text = (result.get("result") or {}).get("text")
    ev_ok = bool(ev_rep and ev_rep.get("ok")) if ev_err is None else False
    chk_ok = bool(chk_rep and chk_rep.get("ok")) if chk_err is None else False
    has_blocking = any(isinstance(u, dict) and u.get("kind") == "blocking" for u in result.get("uncertainties", []))
    if text and ev_ok and chk_ok and not has_blocking:
        result["status"] = "complete"
    else:
        result["status"] = "partial"
    cl.append({"ts": now_ts(), "step": "merge", "note": "status -> %s" % result["status"]})
    write_json(result_path, result)
    return {"ok": True, "status": result["status"], "wrote": result_path}


def selfcheck():
    """最小夹具全流程自检：好夹具、空输入、坏 JSON、悬空标记四类场景。"""
    checks = []

    def ok(cond, name, detail=""):
        checks.append({"name": name, "pass": bool(cond), "detail": detail})
        return bool(cond)

    tmp = tempfile.mkdtemp(prefix="dehedge_selftest_")
    try:
        # ---- 场景 1：空输入目录 ----
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        rep = bootstrap_result(empty_in, os.path.join(tmp, "out1"), os.path.join(tmp, "work1"))
        r1, _ = safe_read_json(os.path.join(tmp, "out1", "result.json"))
        ok(r1 and r1.get("status") == "insufficient_evidence", "empty_input_degrade", str(r1 and r1.get("status")))

        # ---- 场景 2：坏 JSON case.json ----
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(os.path.join(bad_in, "materials"))
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ not valid json ")
        with open(os.path.join(bad_in, "materials", "manuscript.md"), "w", encoding="utf-8") as fh:
            fh.write("Manuscript text.")
        rep = bootstrap_result(bad_in, os.path.join(tmp, "out2"), os.path.join(tmp, "work2"))
        r2, _ = safe_read_json(os.path.join(tmp, "out2", "result.json"))
        ok(r2 and r2.get("status") in VALID_STATUS, "bad_json_no_crash", str(r2 and r2.get("status")))
        ok(any("case.json" in d for d in (r2 or {}).get("degradations", [])), "bad_json_recorded")

        # ---- 场景 3：好夹具全流程 ----
        good_in = os.path.join(tmp, "good_in")
        os.makedirs(os.path.join(good_in, "materials"))
        with open(os.path.join(good_in, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": "selftest-case", "output_contract": ["result", "evidence"]}, fh, ensure_ascii=False)
        manuscript = (
            "# Discussion\n"
            "The intervention appeared to possibly reduce the outcome, although the study "
            "was not randomized and this result may not be generalizable.\n"
        )
        record = (
            "# Study record\n"
            "The study was non-randomized. The intervention reduced the outcome (p=0.03).\n"
        )
        with open(os.path.join(good_in, "materials", "manuscript.md"), "w", encoding="utf-8") as fh:
            fh.write(manuscript)
        with open(os.path.join(good_in, "materials", "study_record.md"), "w", encoding="utf-8") as fh:
            fh.write(record)

        good_out = os.path.join(tmp, "out3")
        good_work = os.path.join(tmp, "work3")
        bootstrap_result(good_in, good_out, good_work)
        result_path = os.path.join(good_out, "result.json")
        r3, _ = safe_read_json(result_path)
        r3["result"]["text"] = (
            "# Discussion\n\nThe intervention reduced the outcome (p=0.03), in a non-randomized study.\n"
        )
        r3["result"]["revision_notes"] = "R01 删除无据疑虑 'may not be generalizable'。[R:R01]\n"
        r3["evidence"] = {
            "schema_version": SCHEMA_VERSION,
            "map": [
                {"claim_id": "S01", "kind": "number", "locator": "materials/study_record.md",
                 "quote": "reduced the outcome (p=0.03)", "strength": "reported", "action": "keep"},
                {"claim_id": "S02", "kind": "limitation", "locator": "materials/study_record.md",
                 "quote": "The study was non-randomized", "strength": "reported", "action": "keep"},
            ],
            "revisions": [
                {"rev_id": "R01", "locator": "materials/manuscript.md", "category": "unsupported_doubt",
                 "decision": "remove", "original_quote": "this result may not be generalizable",
                 "basis_kind": "not_reported", "basis_locator": "materials/study_record.md",
                 "rationale": "材料未报告 external validity 限制，属无据疑虑"},
            ],
            "verification": {},
        }
        r3["change_log"].append({"ts": now_ts(), "step": "write", "note": "fixture"})
        write_json(result_path, r3)

        ev3 = validate_evidence(result_path, good_work)
        ok(ev3.get("ok"), "evidence_validate_good", str(ev3.get("stats")))
        chk3 = check_consistency(result_path, good_work)
        ok(chk3.get("ok"), "check_good")
        merge_reports(result_path, good_work)
        r3f, _ = safe_read_json(result_path)
        ok(r3f.get("status") == "complete", "merge_complete", str(r3f.get("status")))

        # ---- 场景 4：悬空标记应判失败 ----
        r3f["result"]["revision_notes"] += "[R:NOPE]\n"
        write_json(result_path, r3f)
        ev4 = validate_evidence(result_path, good_work)
        ok(ev4.get("ok") is False, "dangling_marker_detected", str(ev4.get("dangling")))

        # ---- 场景 5：误删阴性结果应判失败 ----
        r3f["result"]["revision_notes"] = "R02 删除阴性结果。[R:R02]\n"
        r3f["evidence"]["revisions"].append({
            "rev_id": "R02", "locator": "materials/manuscript.md", "category": "negative_result",
            "decision": "remove", "original_quote": "no effect was observed",
            "basis_kind": "reported", "basis_locator": "materials/study_record.md",
            "basis_quote": "no effect was observed", "rationale": "test",
        })
        write_json(result_path, r3f)
        chk5 = check_consistency(result_path, good_work)
        ok(chk5.get("ok") is False, "negative_result_removal_detected")

        passed = sum(1 for c in checks if c["pass"])
        return {"ok": all(c["pass"] for c in checks), "passed": passed, "total": len(checks), "checks": checks}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(0 if selfcheck().get("ok") else 1)
