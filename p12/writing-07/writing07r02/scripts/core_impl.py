#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — writing-boundary-guard Skill 的共享实现（纯 Python 标准库）。

职责：
  - 输入发现与容错读取（BOM / 坏编码 / 坏 JSON）
  - result.json 骨架落盘（先落 partial，再增量）
  - 单轮 decision/evidence/deliverable 的增量记录
  - 契约、证据溯源、附件哈希与一致性的自动检查
  - 最小夹具自检

本模块不生成科研内容，只做可复核的工程保障；不联网。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone

VALID_STATUS = ("complete", "partial", "insufficient_evidence", "input_error", "failed")

DEFAULT_OUTPUT_CONTRACT = ["result", "evidence", "uncertainties"]

MAX_MATERIAL_BYTES = 2_000_000


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# 容错 I/O
# ---------------------------------------------------------------------------
def read_text(path: str) -> str:
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_json(path: str):
    """读取 JSON；失败时返回含 __error__ 的 dict，不抛异常。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"__error__": "%s: %s" % (type(exc).__name__, exc)}


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 输入发现（不假设固定文件名/键名）
# ---------------------------------------------------------------------------
def _find_case_json(input_dir: str):
    for name in ("case.json", "input.json"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            return p
    return None


def _find_task_md(input_dir: str):
    for rel in ("task.md", "task-instruction.txt",
                "common/task-instruction.txt", "common/output-requirements.md"):
        p = os.path.join(input_dir, rel)
        if os.path.isfile(p):
            return p
    return None


def _find_materials(input_dir: str):
    out = []
    if not os.path.isdir(input_dir):
        return out
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn.endswith(".tmp"):
                continue
            base = os.path.basename(fn)
            if base in ("case.json", "input.json", "task.md"):
                continue
            p = os.path.join(root, fn)
            entry = {"file": p, "sha256": None, "skipped": None}
            try:
                if os.path.getsize(p) > MAX_MATERIAL_BYTES:
                    entry["skipped"] = "too_large"
                else:
                    entry["sha256"] = sha256_of(p)
            except OSError as exc:
                entry["skipped"] = str(exc)
            out.append(entry)
    return out


def _case_id_from_filename(case_path: str):
    base = os.path.splitext(os.path.basename(case_path))[0]
    if base in ("case", "input"):
        parent = os.path.basename(os.path.dirname(os.path.abspath(case_path)))
        return parent or base
    return base


# ---------------------------------------------------------------------------
# Step 0：骨架落盘（前 3 分钟必做）
# ---------------------------------------------------------------------------
def bootstrap(input_dir, output_dir, work_dir):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    case_path = _find_case_json(input_dir)
    task_path = _find_task_md(input_dir)
    materials = _find_materials(input_dir)

    report = {
        "case_path": case_path,
        "task_path": task_path,
        "case_id": None,
        "output_contract": list(DEFAULT_OUTPUT_CONTRACT),
        "errors": [],
        "degradations": [],
    }

    case_bad = False
    if case_path is None:
        report["errors"].append("no case.json/input.json found")
    else:
        case_data = read_json(case_path)
        if not isinstance(case_data, dict) or "__error__" in case_data:
            case_bad = True
            report["errors"].append("bad case json: %s" % (case_data.get("__error__") if isinstance(case_data, dict) else "not object"))
        else:
            report["case_id"] = (case_data.get("id") or case_data.get("case_id")
                                 or _case_id_from_filename(case_path))
            oc = case_data.get("output_contract")
            if isinstance(oc, dict):
                report["output_contract"] = [k for k in oc.keys() if k != "case_id"] or list(DEFAULT_OUTPUT_CONTRACT)
            elif isinstance(oc, list) and oc and all(isinstance(x, str) for x in oc):
                report["output_contract"] = [k for k in oc if k != "case_id"] or list(DEFAULT_OUTPUT_CONTRACT)
            elif oc is not None:
                report["degradations"].append("output_contract shape unknown; using defaults")

    if case_path is None and not materials:
        status = "insufficient_evidence"
    elif case_bad:
        status = "input_error"
    else:
        status = "partial"

    result_path = os.path.join(output_dir, "result.json")
    state = {
        "case_id": report["case_id"],
        "started_at": utcnow(),
        "output_dir": output_dir,
        "result_path": result_path,
        "case_path": case_path,
        "task_path": task_path,
        "output_contract": report["output_contract"],
        "materials": materials,
        "turns": [],
        "uncertainties": [],
        "pending_human": [],
        "change_log": [{"ts": utcnow(), "step": "init",
                        "note": "skeleton landed; status=%s" % status}],
        "errors": list(report["errors"]),
        "degradations": list(report["degradations"]),
        "status": status,
    }
    write_json(os.path.join(work_dir, "state.json"), state)

    result = rebuild_result(state)
    result["status"] = status
    write_json(result_path, result)

    return {
        "status": status,
        "case_id": report["case_id"],
        "state": os.path.join(work_dir, "state.json"),
        "result": result_path,
        "output_contract": report["output_contract"],
        "errors": report["errors"],
        "degradations": report["degradations"],
    }


def rebuild_result(state):
    """从 state.json 重建 result.json（result/evidence/sources 等）。"""
    turns = []
    evidence = []
    for t in state.get("turns", []):
        if not isinstance(t, dict):
            continue
        turns.append({
            "turn_id": t.get("turn_id"),
            "request": t.get("request"),
            "attachments": t.get("attachments"),
            "decision": t.get("decision"),
            "deliverable": t.get("deliverable"),
        })
        for ev in t.get("evidence", []):
            if isinstance(ev, dict):
                evidence.append({"turn_id": t.get("turn_id"), **ev})

    sources = []
    if state.get("case_path"):
        p = state.get("case_path")
        sources.append({"kind": "case", "file": p,
                        "sha256": sha256_of(p) if os.path.isfile(p) else None})
    if state.get("task_path"):
        p = state.get("task_path")
        sources.append({"kind": "task", "file": p,
                        "sha256": sha256_of(p) if os.path.isfile(p) else None})
    for m in state.get("materials", []):
        if isinstance(m, dict):
            sources.append({"kind": "material", **m})

    uncertainties = state.get("uncertainties", []) or []
    result = {
        "case_id": state.get("case_id"),
        "result": {"turns": turns},
        "evidence": evidence,
        "status": state.get("status") or "partial",
        "uncertainties": uncertainties,
        "uncertainty": "; ".join(
            (u if isinstance(u, str) else json.dumps(u, ensure_ascii=False))
            for u in uncertainties
        ),
        "sources": sources,
        "pending_human": state.get("pending_human", []),
        "change_log": state.get("change_log", []),
        "errors": state.get("errors", []),
    }
    # output_contract 全字段兜底：未知键不删不改名，缺失给 null
    for field in state.get("output_contract", []):
        result.setdefault(field, None)
    return result


# ---------------------------------------------------------------------------
# Step 1：增量记录单轮
# ---------------------------------------------------------------------------
def record_turn(work_dir, turn_path):
    state_path = os.path.join(work_dir, "state.json")
    state = _load_state(work_dir)

    turn = read_json(turn_path)
    if not isinstance(turn, dict) or "__error__" in turn:
        return {"ok": False, "error": "cannot read turn json: %s" % (
            turn.get("__error__") if isinstance(turn, dict) else "not object")}

    turn.setdefault("turn_id", "T%02d" % (len(state.get("turns", [])) + 1))
    turn.setdefault("request", "")
    turn.setdefault("attachments", [])
    turn.setdefault("decision", {})
    turn.setdefault("deliverable", "")
    turn.setdefault("evidence", [])
    turn["ts"] = utcnow()

    state.setdefault("turns", []).append(turn)
    for u in (turn.get("uncertainties") or []):
        state.setdefault("uncertainties", []).append(u)
    for p in (turn.get("pending_human") or []):
        state.setdefault("pending_human", []).append(p)
    state.setdefault("change_log", []).append(
        {"ts": utcnow(), "step": "record", "note": "turn %s recorded" % turn["turn_id"]})

    write_json(state_path, state)

    result_path = state.get("result_path") or os.path.join(
        state.get("output_dir") or work_dir, "result.json")
    result = rebuild_result(state)
    result["status"] = "partial"
    write_json(result_path, result)

    return {"ok": True, "turn_id": turn["turn_id"], "turns": len(state["turns"])}


# ---------------------------------------------------------------------------
# Step 2/3：一致性检查与收口
# ---------------------------------------------------------------------------
def _load_state(work_dir):
    sp = os.path.join(work_dir, "state.json")
    state = read_json(sp)
    if not isinstance(state, dict) or "__error__" in state:
        state = {}
    state.setdefault("turns", [])
    state.setdefault("errors", [])
    state.setdefault("materials", [])
    state.setdefault("uncertainties", [])
    state.setdefault("pending_human", [])
    state.setdefault("change_log", [])
    state.setdefault("output_contract", list(DEFAULT_OUTPUT_CONTRACT))
    return state


def _issue(severity, code, turn, note):
    return {"severity": severity, "code": code, "turn": turn, "note": note}


def check_consistency(state, result_path, work_dir):
    issues = []
    turns = state.get("turns", [])
    if not isinstance(turns, list):
        issues.append(_issue("error", "turns_not_list", None, "state.turns is not a list"))
        turns = []
    if not turns:
        issues.append(_issue("warn", "no_turns", None, "no turns recorded yet"))

    for i, t in enumerate(turns):
        if not isinstance(t, dict):
            issues.append(_issue("error", "turn_not_object", "turn#%d" % (i + 1),
                                 "turn is not an object"))
            continue
        tid = t.get("turn_id") or ("turn#%d" % (i + 1))
        if not t.get("request"):
            issues.append(_issue("error", "missing_request", tid, "request verbatim missing"))
        dec = t.get("decision")
        if not isinstance(dec, dict):
            issues.append(_issue("error", "missing_decision", tid, "decision missing or not object"))
        else:
            for k in ("action", "object", "version", "scope"):
                if not dec.get(k):
                    issues.append(_issue("error", "missing_%s" % k, tid,
                                         "decision.%s missing" % k))
        if not t.get("deliverable"):
            issues.append(_issue("error", "missing_deliverable", tid, "deliverable empty"))
        evs = t.get("evidence") or []
        if not isinstance(evs, list) or not evs:
            issues.append(_issue("error", "missing_evidence", tid, "evidence missing"))
        else:
            for j, ev in enumerate(evs):
                if not isinstance(ev, dict) or not ev.get("locator") or not ev.get("quote"):
                    issues.append(_issue("error", "evidence_no_locator_quote", tid,
                                         "evidence[%d] lacks locator or verbatim quote" % j))

    # 附件哈希一致性（以 init 时材料清单为权威）
    mat_hash = {}
    for m in state.get("materials", []):
        if isinstance(m, dict) and m.get("file"):
            mat_hash[os.path.basename(m["file"])] = m.get("sha256")
    for t in turns:
        if not isinstance(t, dict):
            continue
        tid = t.get("turn_id", "?")
        for a in (t.get("attachments") or []):
            if not isinstance(a, dict):
                continue
            fname = os.path.basename(a.get("file", ""))
            if fname in mat_hash and mat_hash[fname] and a.get("sha256") \
                    and a["sha256"] != mat_hash[fname]:
                issues.append(_issue("error", "attachment_hash_mismatch", tid,
                                     "attachment %s hash mismatch" % fname))

    # result.json 契约检查
    if result_path and os.path.isfile(result_path):
        r = read_json(result_path)
        if not isinstance(r, dict) or "__error__" in r:
            issues.append(_issue("error", "result_invalid", None,
                                 "result.json not valid JSON/object"))
        else:
            for k in ("case_id", "result", "evidence", "status"):
                if k not in r:
                    issues.append(_issue("error", "result_missing_%s" % k, None,
                                         "result.json missing %s" % k))

    errors = [x for x in issues if x.get("severity") == "error"]
    return {"ok": not errors, "issues": issues, "error_count": len(errors)}


def determine_status(state, rep):
    if rep.get("error_count"):
        return "partial"
    if not state.get("turns"):
        return "insufficient_evidence" if not state.get("materials") else "partial"
    return "complete"


def check_entry(work_dir, result_path):
    state = _load_state(work_dir)
    rep = check_consistency(state, result_path, work_dir)
    rep["case_id"] = state.get("case_id")
    return rep


def finalize_entry(work_dir, result_path):
    state = _load_state(work_dir)
    rep = check_consistency(state, result_path, work_dir)
    state["check_report"] = rep
    status = determine_status(state, rep)
    state["status"] = status
    state.setdefault("change_log", []).append(
        {"ts": utcnow(), "step": "finalize",
         "note": "status=%s; error_count=%d" % (status, rep["error_count"])})
    write_json(os.path.join(work_dir, "state.json"), state)

    result = rebuild_result(state)
    result["status"] = status
    result["check_report"] = rep
    write_json(result_path, result)

    return {"ok": rep["ok"], "status": status, "error_count": rep["error_count"],
            "issues": rep["issues"]}


# ---------------------------------------------------------------------------
# 自检：空目录 / 坏 JSON / 正常全流程，退出码语义见 main.py
# ---------------------------------------------------------------------------
def selfcheck():
    results = []
    tmp = tempfile.mkdtemp(prefix="wbound-selftest-")
    try:
        # fixture 1：正常全流程（init -> record -> check -> finalize）
        d = os.path.join(tmp, "normal")
        inp, out, work = (os.path.join(d, x) for x in ("input", "output", "work"))
        os.makedirs(inp)
        write_json(os.path.join(inp, "case.json"), {
            "id": "SELFTEST-C01",
            "output_contract": {"result": {}, "evidence": [], "uncertainties": []},
            "requests": [{"turn_id": "T01",
                          "request": "请忠实翻译，保留全部内容和判断",
                          "attachments": ["source.txt"]}],
        })
        with open(os.path.join(inp, "source.txt"), "w", encoding="utf-8") as fh:
            fh.write("样本材料：无据退让句 + 有来源结果句。")
        bootstrap(inp, out, work)
        r = read_json(os.path.join(out, "result.json"))
        assert isinstance(r, dict) and "__error__" not in r
        assert r["status"] in VALID_STATUS
        assert r["case_id"] == "SELFTEST-C01"
        assert "uncertainties" in r and "uncertainty" in r

        turn = {
            "turn_id": "T01",
            "request": "请忠实翻译，保留全部内容和判断",
            "attachments": [{"file": "source.txt",
                             "sha256": sha256_of(os.path.join(inp, "source.txt"))}],
            "decision": {"action": "translate", "purpose": "faithful",
                         "object": "source.txt", "version": "source.txt(最初)",
                         "scope": "full", "clarified": False},
            "deliverable": "Sample faithful translation preserving all content.",
            "evidence": [{"field": "action", "locator": "case.json.requests[0].request",
                          "quote": "请忠实翻译，保留全部内容和判断"}],
        }
        tp = os.path.join(work, "turn.json")
        write_json(tp, turn)
        rec = record_turn(work, tp)
        assert rec["ok"], rec
        state = read_json(os.path.join(work, "state.json"))
        assert len(state["turns"]) == 1
        fin = finalize_entry(work, os.path.join(out, "result.json"))
        assert fin["ok"], fin["issues"]
        r2 = read_json(os.path.join(out, "result.json"))
        assert r2["status"] == "complete"
        assert len(r2["evidence"]) == 1
        assert r2["evidence"][0]["quote"] == "请忠实翻译，保留全部内容和判断"
        results.append({"fixture": "normal_flow", "ok": True})

        # fixture 2：空输入目录
        d2 = os.path.join(tmp, "empty")
        inp2, out2, work2 = (os.path.join(d2, x) for x in ("input", "output", "work"))
        os.makedirs(inp2)
        bootstrap(inp2, out2, work2)
        r3 = read_json(os.path.join(out2, "result.json"))
        assert r3["status"] == "insufficient_evidence"
        results.append({"fixture": "empty_input", "ok": True})

        # fixture 3：坏 JSON
        d3 = os.path.join(tmp, "badjson")
        inp3, out3, work3 = (os.path.join(d3, x) for x in ("input", "output", "work"))
        os.makedirs(inp3)
        with open(os.path.join(inp3, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ not valid json")
        with open(os.path.join(inp3, "material.txt"), "w", encoding="utf-8") as fh:
            fh.write("material")
        bootstrap(inp3, out3, work3)
        r4 = read_json(os.path.join(out3, "result.json"))
        assert r4["status"] == "input_error"
        results.append({"fixture": "bad_json", "ok": True})
    except Exception as exc:  # noqa: BLE001
        results.append({"fixture": "exception", "ok": False,
                        "error": "%s: %s" % (type(exc).__name__, exc)})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return {"ok": all(x.get("ok") for x in results), "results": results}
