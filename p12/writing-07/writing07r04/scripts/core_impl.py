#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 边界感知科研写作 Skill 共享实现（纯标准库）。

职责：输入发现与容错读取、骨架落盘、材料/轮次索引、证据溯源校验、一致性检查、
报告合并、增量记录与最小自检。本模块不生成任何科研内容（由模型按 SKILL.md 完成）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录
MATERIAL_EXTS = {".txt", ".md", ".json", ".csv", ".tsv"}
STATUS_VALUES = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}
TURN_FIELDS = ("turn_id", "request", "action", "object", "version", "scope")
RECORD_KIND_KEY = {
    "evidence": "evidence",
    "uncertainty": "uncertainties",
    "pending_human": "pending_human",
    "limitation": "limitations",
}


def _ts():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def write_json(path, obj):
    """原子写 JSON，目录不存在时自动创建。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".tmp_%d.json" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_text(path, cap=MAX_FILE_BYTES):
    """按 utf-8-sig → gb18030 → latin-1 容错读取，返回 (text, encoding, error)。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return "", "", "read_error:%s" % e
    if size > cap:
        return "", "", "too_large:%d" % size
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return "", "", "read_error:%s" % e
    for enc in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc, None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", "replace"), "latin-1", "undecodable"


def read_json(path):
    text, _enc, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, "bad_json:%s" % e


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def list_materials(root, exts=MATERIAL_EXTS):
    """递归收集材料文件，跳过 work/output/.git 目录。"""
    out = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {"work", "output", ".git"}]
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() in exts:
                p = os.path.join(base, fn)
                try:
                    sz = os.path.getsize(p)
                except OSError:
                    continue
                out.append((p, sz))
    return out


def discover_case(input_dir):
    """发现 case、task 与材料，返回 (case, case_path, task_path, materials, errors)。"""
    errors = []
    case, case_path = None, None
    for name in ("case.json", "input.json", "case.jsonl"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            obj, err = read_json(p)
            case_path = p
            if obj is not None:
                case = obj
            else:
                errors.append("case_json:%s" % err)
            break
    if case_path is None:
        # 兜底：任意顶层 JSON（排除 materials 与常见材料名）
        _skip = {"evidence", "requests", "editor-source-v2", "document", "source"}
        for p, _sz in list_materials(input_dir):
            if "/materials/" in p.replace("\\", "/"):
                continue
            stem = os.path.splitext(os.path.basename(p))[0].lower()
            if stem in _skip:
                continue
            obj, err = read_json(p)
            if obj is not None and isinstance(obj, dict):
                case, case_path = obj, p
                break
    task_path = None
    for name in ("task.md", "task.txt", "task-instruction.txt"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            task_path = p
            break
    mats = []
    for p, sz in list_materials(input_dir):
        if case_path and os.path.abspath(p) == os.path.abspath(case_path):
            continue
        if task_path and os.path.abspath(p) == os.path.abspath(task_path):
            continue
        mats.append({"path": p, "relpath": os.path.relpath(p, input_dir).replace("\\", "/"),
                     "size": sz, "sha256": sha256_file(p)})
    return case, case_path, task_path, mats, errors


def _norm_turn(item, i):
    if isinstance(item, str):
        return {"turn_id": "T%02d" % (i + 1), "request": item, "attachments": []}
    if isinstance(item, dict):
        rid = item.get("id") or item.get("turn_id") or item.get("request_id") or ("T%02d" % (i + 1))
        req = (item.get("request") or item.get("text") or item.get("message")
               or item.get("user") or item.get("instruction") or "")
        att = item.get("attachments") or item.get("files") or item.get("materials") or []
        return {"turn_id": str(rid), "request": str(req),
                "attachments": att if isinstance(att, list) else [att]}
    return {"turn_id": "T%02d" % (i + 1), "request": str(item), "attachments": []}


def extract_turns(case, materials):
    """尽力抽取逐轮请求。返回 (turns, errors)。"""
    turns = []
    errs = []
    if isinstance(case, dict):
        for key in ("turns", "requests", "rounds", "messages", "conversation", "steps"):
            v = case.get(key)
            if isinstance(v, list):
                for i, item in enumerate(v):
                    turns.append(_norm_turn(item, i))
                break
    if not turns:
        for m in materials:
            if os.path.basename(m.get("path", "")) != "requests.json":
                continue
            obj, _e = read_json(m["path"])
            if isinstance(obj, list):
                for i, item in enumerate(obj):
                    turns.append(_norm_turn(item, i))
                break
            if isinstance(obj, dict):
                for key in ("turns", "requests", "rounds", "messages"):
                    if isinstance(obj.get(key), list):
                        for i, item in enumerate(obj[key]):
                            turns.append(_norm_turn(item, i))
                        break
                if turns:
                    break
    if not turns:
        errs.append("no_turns_found: 未发现逐轮请求结构，请在 turn_index.json 手工补充")
    return turns, errs


def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：落盘 result.json 骨架 + turn_index.json + contract_meta.json。"""
    ts = _ts()
    case, case_path, task_path, mats, errors = discover_case(input_dir)
    runtime = {"started_at": ts, "updated_at": ts, "errors": errors[:]}
    contract = {}
    case_id = "unknown"
    status = "insufficient_evidence"
    note = "空输入目录：未发现 case.json 或材料"
    turns = []

    if case_path is None and not mats:
        status = "insufficient_evidence"
        note = "空输入目录：未发现 case.json 或材料"
    elif case is None and case_path is not None:
        status = "input_error"
        note = "case JSON 无法解析"
    else:
        if isinstance(case, dict):
            case_id = str(case.get("id") or case.get("case_id")
                          or (os.path.splitext(os.path.basename(case_path))[0] if case_path else "case"))
            oc = case.get("output_contract")
            if isinstance(oc, dict) and oc:
                contract = dict(oc)
            turns, terr = extract_turns(case, mats)
            errors.extend(terr)
        elif case_path:
            case_id = os.path.splitext(os.path.basename(case_path))[0]
        status = "partial"
        note = "骨架已落盘，待逐轮判定"

    result = {
        "case_id": case_id,
        "status": status,
        "result": {"turns": []},
        "evidence": [],
        "uncertainties": [],
        "deliverable": None,
        "sources": [{"path": m["relpath"], "sha256": m["sha256"], "size": m["size"],
                     "parse_status": "pending"} for m in mats],
        "pending_human": [],
        "limitations": [],
        "change_log": [{"ts": ts, "step": "init", "note": note}],
        "runtime": runtime,
    }
    for k, v in contract.items():
        if k not in result:
            result[k] = v if v is not None else None

    turn_index = {
        "case_id": case_id,
        "input_dir": os.path.abspath(input_dir),
        "case_path": case_path,
        "task_path": task_path,
        "materials": [{"relpath": m["relpath"], "sha256": m["sha256"], "size": m["size"],
                       "parse_status": "pending", "notes": []} for m in mats],
        "turns": turns,
        "errors": errors,
        "updated_at": ts,
    }
    contract_meta = {
        "input_dir": os.path.abspath(input_dir),
        "case_path": case_path,
        "task_path": task_path,
        "contract_keys": list(contract.keys()),
        "updated_at": ts,
    }
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "turn_index.json"), turn_index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)
    return {"ok": True, "case_id": case_id, "status": status,
            "materials": len(mats), "turns": len(turns), "errors": errors}


def _load_meta(work_dir):
    meta, _e = read_json(os.path.join(work_dir, "contract_meta.json"))
    return meta if isinstance(meta, dict) else {}


def _normalize(s):
    if s is None:
        return ""
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _quote_match(file_text, quote):
    a = _normalize(file_text)
    b = _normalize(quote)
    if not b:
        return "empty_quote"
    if b in a:
        return "exact"
    a2 = re.sub(r"\s+", " ", a)
    b2 = re.sub(r"\s+", " ", b).strip()
    if b2 and b2 in a2:
        return "relaxed"
    return "not_found"


def _split_locator(locator):
    if not locator:
        return None, None
    if "#" in locator:
        fpart, _sep, anchor = locator.partition("#")
        return (fpart or None), (anchor or None)
    return locator, None


def validate_evidence(result_path, work_dir):
    """Step 3：校验每条 evidence 的 locator + 逐字 quote 与材料一致。"""
    ts = _ts()
    meta = _load_meta(work_dir)
    input_dir = meta.get("input_dir", os.path.dirname(result_path))
    res, err = read_json(result_path)
    if res is None:
        rep = {"ok": False, "ts": ts, "error": err, "items": []}
        write_json(os.path.join(work_dir, "evidence_report.json"), rep)
        return rep
    evidence = res.get("evidence", []) if isinstance(res.get("evidence"), list) else []
    turns = (res.get("result") or {}).get("turns", [])
    turn_ids = {str(t.get("turn_id")) for t in turns if isinstance(t, dict)}
    items, ok = [], True
    for e in evidence:
        cid, tid, loc, quote = e.get("claim_id"), e.get("turn_id"), e.get("locator", ""), e.get("quote", "")
        problems, match = [], None
        if not cid:
            problems.append("missing_claim_id")
        if not tid:
            problems.append("missing_turn_id")
        elif tid not in turn_ids:
            problems.append("dangling_turn_id:%s" % tid)
        fpart, _anchor = _split_locator(loc)
        if not fpart:
            problems.append("missing_locator_file")
        else:
            fp = os.path.join(input_dir, fpart)
            if not os.path.isfile(fp):
                problems.append("locator_file_missing:%s" % fpart)
                match = "not_found"
            else:
                text, _enc, rerr = read_text(fp)
                if rerr:
                    problems.append("locator_read_error:%s" % rerr)
                    match = "unreadable"
                else:
                    match = _quote_match(text, quote)
                    if match == "not_found":
                        problems.append("quote_not_found")
                    elif match == "empty_quote":
                        problems.append("empty_quote")
        items.append({"claim_id": cid, "turn_id": tid, "locator": loc, "match": match,
                      "problems": problems})
        if problems:
            ok = False
    uncovered = []
    for t in turns:
        tid = str(t.get("turn_id"))
        has_ev = any(str(e.get("turn_id")) == tid for e in evidence)
        if bool(t.get("deliverable")) and not has_ev and not bool(t.get("clarification_needed")):
            uncovered.append({"turn_id": tid, "note": "deliverable_without_evidence"})
    if uncovered:
        ok = False
    rep = {"ok": ok, "ts": ts, "evidence_checked": len(items), "items": items,
           "uncovered": uncovered}
    write_json(os.path.join(work_dir, "evidence_report.json"), rep)
    return rep


def check_consistency(result_path, work_dir):
    """Step 3：四元组完整性、状态诚实性、不确定项覆盖检查。"""
    ts = _ts()
    res, err = read_json(result_path)
    if res is None:
        rep = {"ok": False, "ts": ts, "error": err}
        write_json(os.path.join(work_dir, "check_report.json"), rep)
        return rep
    problems = []
    status = res.get("status")
    if status not in STATUS_VALUES:
        problems.append("invalid_status:%s" % status)
    turns = (res.get("result") or {}).get("turns", [])
    for t in turns:
        tid = t.get("turn_id")
        for f in TURN_FIELDS:
            if f not in t or t.get(f) in (None, ""):
                problems.append("turn_%s_missing_%s" % (tid, f))
        if bool(t.get("clarification_needed")) and t.get("deliverable"):
            pass  # 澄清回复本身是合法交付；是否越界由模型按 SKILL.md 判断
    if turns and status == "insufficient_evidence":
        problems.append("status_insufficient_but_turns_present")
    if not turns and status == "complete":
        problems.append("status_complete_but_no_turns")
    markers = []
    for t in turns:
        blob = str(t.get("note", "")) + " " + str(t.get("request", ""))
        for m in ("[无法解析]", "[待确认]", "[冲突待确认]", "[版本待确认]", "[原文如此]"):
            if m in blob and m not in markers:
                markers.append(m)
    unc = res.get("uncertainties", [])
    rep = {"ok": not problems, "ts": ts, "turns_checked": len(turns), "problems": problems,
           "uncertainty_markers": markers,
           "uncertainties_count": len(unc) if isinstance(unc, list) else 0}
    write_json(os.path.join(work_dir, "check_report.json"), rep)
    return rep


def merge_reports(result_path, work_dir):
    """Step 4：合并 evidence/check 报告，回填 sources，按规则提升 status。"""
    ts = _ts()
    res, err = read_json(result_path)
    if res is None:
        return {"ok": False, "error": err}
    ev_rep, _ = read_json(os.path.join(work_dir, "evidence_report.json"))
    chk_rep, _ = read_json(os.path.join(work_dir, "check_report.json"))
    loc_sources = {}
    for e in (res.get("evidence") or []):
        fpart, _a = _split_locator(e.get("locator", ""))
        if fpart:
            loc_sources.setdefault(fpart, set()).add(e.get("claim_id"))
    srcs = [s for s in (res.get("sources") or [])]
    _norm_path = lambda p: (p or "").replace("\\", "/")
    for fpart, cids in loc_sources.items():
        if not any(_norm_path(s.get("path")) == _norm_path(fpart) for s in srcs):
            srcs.append({"path": _norm_path(fpart), "role": "evidence_locator",
                         "claims": sorted(c for c in cids if c)})
    res["sources"] = srcs
    res.setdefault("_reports", {})
    res["_reports"]["evidence"] = ev_rep if isinstance(ev_rep, dict) else None
    res["_reports"]["check"] = chk_rep if isinstance(chk_rep, dict) else None

    turns = (res.get("result") or {}).get("turns", [])
    ev_ok = bool(ev_rep and ev_rep.get("ok"))
    chk_ok = bool(chk_rep and chk_rep.get("ok"))
    all_delivered = bool(turns) and all(
        bool(t.get("deliverable")) or bool(t.get("clarification_needed")) for t in turns)
    unresolved = len(res.get("uncertainties") or []) > 0
    if turns and all_delivered and ev_ok and chk_ok and not unresolved:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    res["runtime"] = res.get("runtime") or {}
    res["runtime"]["updated_at"] = ts
    res["change_log"] = res.get("change_log") or []
    res["change_log"].append({"ts": ts, "step": "merge",
                              "note": "合并报告，status=%s" % res["status"]})
    write_json(result_path, res)
    return {"ok": True, "status": res["status"]}


def record_entry(result_path, kind, data):
    """Step 2：增量追加 turn/evidence/uncertainty/pending_human/limitation。

    turn 记录追加不覆盖（历史快照不可变）；其余列表可批量或单条追加。
    """
    ts = _ts()
    res, err = read_json(result_path)
    if res is None:
        return {"ok": False, "error": err}
    if kind == "turn":
        if not isinstance(data, dict):
            return {"ok": False, "error": "turn_data_must_be_object"}
        turns = res.setdefault("result", {}).setdefault("turns", [])
        tid = str(data.get("turn_id") or ("T%02d" % (len(turns) + 1)))
        if any(str(t.get("turn_id")) == tid for t in turns):
            return {"ok": False, "error": "turn_exists_append_only:%s" % tid}
        entry = dict(data)
        entry["turn_id"] = tid
        turns.append(entry)
    elif kind in RECORD_KIND_KEY:
        key = RECORD_KIND_KEY[kind]
        lst = res.setdefault(key, [])
        if isinstance(data, list):
            lst.extend(dict(x) for x in data)
        else:
            lst.append(dict(data))
    else:
        return {"ok": False, "error": "unknown_kind:%s" % kind}
    res["change_log"] = res.get("change_log") or []
    res["change_log"].append({"ts": ts, "step": "record", "note": "kind=%s" % kind})
    res.setdefault("runtime", {})["updated_at"] = ts
    write_json(result_path, res)
    return {"ok": True, "kind": kind}


def selfcheck():
    """最小夹具全流程自检（空输入/坏 JSON/缺输入/正常输入），ok=True 表示通过。"""
    ts = _ts()
    checks = []
    tmp = tempfile.mkdtemp(prefix="boundary_selftest_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        os.makedirs(os.path.join(inp, "materials"))
        write_json(os.path.join(inp, "case.json"), {
            "id": "C99",
            "output_contract": {"result": None, "evidence": [], "uncertainties": [], "deliverable": None},
            "turns": [{"id": "T01", "request": "请把原稿逐句译成英文", "attachments": ["source.txt"]}],
        })
        with open(os.path.join(inp, "materials", "source.txt"), "w", encoding="utf-8") as f:
            f.write("结果显著（p<0.05），但可能存在混杂。\n")
        r = bootstrap_result(inp, out, work)
        checks.append({"name": "bootstrap_partial", "ok": r.get("status") == "partial"})
        res_path = os.path.join(out, "result.json")
        record_entry(res_path, "turn", {
            "turn_id": "T01", "request": "请把原稿逐句译成英文", "action": "translate",
            "object": "source.txt", "version": "v1", "scope": "full",
            "clarification_needed": False,
            "deliverable": {"kind": "main_response", "snapshot": True}})
        record_entry(res_path, "evidence", {
            "claim_id": "E01", "turn_id": "T01", "locator": "materials/source.txt#L1",
            "quote": "结果显著（p<0.05），但可能存在混杂。", "target": "忠实翻译依据"})
        v = validate_evidence(res_path, work)
        c = check_consistency(res_path, work)
        m = merge_reports(res_path, work)
        res2, _ = read_json(res_path)
        checks.append({"name": "evidence_ok", "ok": bool(v.get("ok"))})
        checks.append({"name": "check_ok", "ok": bool(c.get("ok"))})
        checks.append({"name": "merge_complete", "ok": m.get("ok") and res2.get("status") == "complete"})

        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        eout, ework = os.path.join(tmp, "eout"), os.path.join(tmp, "ework")
        os.makedirs(eout)
        os.makedirs(ework)
        er = bootstrap_result(empty, eout, ework)
        checks.append({"name": "empty_input_degrades", "ok": er.get("status") == "insufficient_evidence"})

        bad = os.path.join(tmp, "bad")
        os.makedirs(bad)
        with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not valid json")
        bout, bwork = os.path.join(tmp, "bout"), os.path.join(tmp, "bwork")
        os.makedirs(bout)
        os.makedirs(bwork)
        br = bootstrap_result(bad, bout, bwork)
        checks.append({"name": "bad_json_input_error", "ok": br.get("status") == "input_error"})

        miss = os.path.join(tmp, "missing")
        mout, mwork = os.path.join(tmp, "mout"), os.path.join(tmp, "mwork")
        os.makedirs(mout)
        os.makedirs(mwork)
        mr = bootstrap_result(miss, mout, mwork)
        checks.append({"name": "missing_input_degrades", "ok": mr.get("status") == "insufficient_evidence"})

        # 追加不覆盖校验：同一 turn_id 第二次 record 应失败
        r2 = record_entry(res_path, "turn", {"turn_id": "T01", "request": "x", "action": "judge"})
        checks.append({"name": "turn_append_only", "ok": not r2.get("ok")})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ok = len(checks) >= 7 and all(c.get("ok") for c in checks)
    return {"ok": ok, "ts": ts, "checks": checks}
