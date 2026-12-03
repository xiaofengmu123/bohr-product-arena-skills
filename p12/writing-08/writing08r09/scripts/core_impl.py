#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（仅 Python 标准库）。

职责边界（重要）：
- 只做：输入发现、结果骨架落盘、证据溯源校验、产物一致性检查、报告合并与最小自检；
- 不做：任何术语/定义/引文/概念判断等科研内容——这些由调用 Agent 依据真实材料撰写。

本模块被 scripts/main.py 与 scripts/selftest.py 复用；字段口径以 references/conventions.md
为准，两侧必须保持一致。
"""
from __future__ import annotations

import datetime
import json
import os
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# 常量：输出契约、状态枚举、字段口径（与 conventions.md 对齐）
# ---------------------------------------------------------------------------
ARTIFACTS = ["terms", "pending", "sources", "evidence", "changes", "run_log", "summary"]
ARTIFACT_FILES = {
    "terms": "terms.json",
    "pending": "pending.json",
    "sources": "sources.json",
    "evidence": "evidence.json",
    "changes": "changes.json",
    "run_log": "run-log.json",
    "summary": "summary.md",
}
DEFAULT_OUTPUT_CONTRACT = dict(ARTIFACT_FILES)

STATUSES = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}
READING_STATES = {"read", "unread", "missing", "access_failed", "concept_mismatch"}
TERM_STATUSES = {"collected", "pending", "merged", "deprecated"}
REVIEW_STATUSES = {"verified", "to_verify", "disputed", "not_reported"}
PENDING_REASONS = {
    "missing", "unread", "access_failed", "concept_mismatch",
    "insufficient_evidence", "disputed",
}
# 案例形态判定所依据的输入文件特征
CASE_SIGNALS = {
    "C03": ("change-requests.json", "change_requests.json", "变更请求"),
    "C01": ("existing-library.json", "existing_terms.json", "existing_library.json"),
    "C02": ("brief.json", "concepts.json", "themes.json"),
}

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单材料文件上限，超限跳过并记录


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# 文件 I/O（容错：BOM、坏编码、坏 JSON 均不抛异常）
# ---------------------------------------------------------------------------
def load_text(path, default: str = "") -> str:
    p = Path(path)
    if not p.exists():
        return default
    try:
        return p.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return default


def load_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    if p.stat().st_size > MAX_FILE_BYTES:
        return default
    text = load_text(p)
    if not text.strip():
        return default
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return default


def write_json(path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def write_text(path, text) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# 输入发现：不假设固定文件名/键名，坏输入一律降级不崩溃
# ---------------------------------------------------------------------------
def _pick_case_file(input_dir: Path):
    for name in ("case.json", "input.json"):
        if (input_dir / name).exists():
            return input_dir / name
    for p in sorted(input_dir.glob("*.json")):
        data = load_json(p)
        if isinstance(data, dict) and any(
            k in data for k in ("id", "case_id", "case", "domain", "field", "output_contract", "materials")
        ):
            return p
    return None


def discover_input(input_dir: str) -> dict:
    """扫描 /input，返回 case 元信息与材料清单；缺文件/坏 JSON 记录而不抛异常。"""
    root = Path(input_dir)
    meta = {
        "input_dir": str(root),
        "case_file": None,
        "task_file": None,
        "case_data": None,
        "case_parse_error": False,
        "case_id": None,
        "case_type": "unknown",
        "domain": None,
        "output_contract": dict(DEFAULT_OUTPUT_CONTRACT),
        "materials": [],
        "errors": [],
        "degradations": [],
    }
    if not root.exists():
        meta["errors"].append("输入目录不存在: %s" % input_dir)
        return meta

    case_file = _pick_case_file(root)
    meta["case_file"] = str(case_file) if case_file else None
    if case_file is not None:
        data = load_json(case_file)
        if data is None:
            meta["case_parse_error"] = True
            meta["errors"].append("case 文件无法解析为 JSON: %s" % case_file.name)
            meta["case_id"] = case_file.stem
        else:
            meta["case_data"] = data
            meta["case_id"] = data.get("case_id") or data.get("id") or case_file.stem
            meta["domain"] = data.get("domain") or data.get("field") or data.get("subfield")
            oc = data.get("output_contract")
            if isinstance(oc, dict) and oc:
                meta["output_contract"] = dict(oc)
            elif isinstance(oc, list):
                meta["output_contract"] = {k: ARTIFACT_FILES.get(k, k + ".json") for k in oc}
    else:
        meta["case_id"] = None
        meta["errors"].append("未找到 case.json / input.json")

    task_file = root / "task.md"
    if not task_file.exists():
        task_file = next(iter(sorted(root.glob("*.md"))), None)
    meta["task_file"] = str(task_file) if task_file else None

    # 材料清单：递归扫描（排除 case/task 自身）
    excluded = {Path(case_file).name if case_file else None, task_file.name if task_file else None}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.name in excluded or p.name.startswith("."):
            continue
        if p.stat().st_size > MAX_FILE_BYTES:
            meta["degradations"].append("材料超 2MB 已跳过: %s" % p.name)
            continue
        if p.suffix.lower() in (".json", ".md", ".txt", ".csv"):
            rel = str(p.relative_to(root))
            meta["materials"].append({"path": rel, "size": p.stat().st_size, "state": "unread"})

    meta["case_type"] = detect_case_type(meta)
    return meta


def detect_case_type(meta: dict) -> str:
    data = meta.get("case_data") or {}
    if isinstance(data, dict):
        if any(k in data for k in ("change_requests", "change-requests", "requests")):
            return "C03"
        if any(k in data for k in ("existing_library", "existing-library", "existing_terms", "old_terms")):
            return "C01"
        if any(k in data for k in ("brief", "concepts", "themes", "topics", "target_count", "quantity_target")):
            return "C02"
    names = {m["path"].rsplit("/", 1)[-1].lower() for m in meta.get("materials", [])}
    for ctype, sigs in CASE_SIGNALS.items():
        if any(s.lower() in names for s in sigs):
            return ctype
    return "unknown"


# ---------------------------------------------------------------------------
# 结果骨架：先落盘合法 partial，再增量改进（前 3 分钟硬规则）
# ---------------------------------------------------------------------------
def build_result_skeleton(meta: dict, status: str, output_dir: str) -> dict:
    outputs = {}
    for name in ARTIFACTS:
        fname = meta.get("output_contract", DEFAULT_OUTPUT_CONTRACT).get(name, ARTIFACT_FILES[name])
        outputs[name] = {
            "file": fname,
            "path": str(Path(output_dir) / fname),
            "status": "missing",
            "count": None,
        }
    return {
        "case_id": meta.get("case_id") or "unknown",
        "case_type": meta.get("case_type", "unknown"),
        "domain": meta.get("domain"),
        "status": status,
        "outputs": outputs,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "step": "init", "note": "落盘结果骨架 status=%s" % status}],
        "errors": list(meta.get("errors", [])),
        "degradations": list(meta.get("degradations", [])),
        "runtime": {"started_at": now_iso(), "finished_at": None},
    }


def _empty_artifact(name: str) -> object:
    if name == "summary":
        return "# 术语库建设摘要\n\n（空输入/坏输入，未产生有效结果，详见 result.json 的 errors。）\n"
    key = {"terms": "terms", "pending": "pending", "sources": "sources",
           "evidence": "evidence", "changes": "changes", "run_log": "entries"}.get(name, name)
    if name == "run_log":
        return {"case_id": None, "started_at": None, "finished_at": None, "steps": [], "unfinished": []}
    return {key: []}


def write_empty_artifacts(output_dir: str, note: str) -> None:
    """坏/空输入时写入最小合法产物，保证七个契约文件可打开、可解析。"""
    for name in ARTIFACTS:
        fname = ARTIFACT_FILES[name]
        path = Path(output_dir) / fname
        if not path.exists():
            if fname.endswith(".md"):
                write_text(str(path), _empty_artifact(name))
            else:
                write_json(str(path), _empty_artifact(name))


def bootstrap(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """Step 0：发现输入 → 落盘 result.json 骨架 + 工作索引。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    meta = discover_input(input_dir)

    if meta["case_parse_error"]:
        status = "input_error"
    elif meta["case_file"] is None and not meta["materials"]:
        status = "insufficient_evidence"
    else:
        status = "partial"

    result = build_result_skeleton(meta, status, output_dir)
    write_json(str(Path(output_dir) / "result.json"), result)

    write_json(str(Path(work_dir) / "contract_meta.json"), {
        "case_id": meta.get("case_id"),
        "case_type": meta.get("case_type"),
        "domain": meta.get("domain"),
        "output_contract": meta.get("output_contract"),
        "case_file": meta.get("case_file"),
        "task_file": meta.get("task_file"),
        "input_dir": meta.get("input_dir"),
    })
    write_json(str(Path(work_dir) / "material_index.json"), {
        "materials": meta.get("materials", []),
        "claims": [],
        "conflicts": [],
        "gaps": [],
        "note": "Agent 逐材料读取后回填 claims/conflicts/gaps；每条 claim 需含 locator + 逐字 quote。",
    })

    if status in ("input_error", "insufficient_evidence"):
        write_empty_artifacts(output_dir, "input=%s" % status)
    return result


# ---------------------------------------------------------------------------
# 产物装载与索引（校验与合并共用）
# ---------------------------------------------------------------------------
def collect_artifacts(output_dir: str) -> dict:
    """读取七产物；缺文件/坏 JSON 记录在 report 而非抛异常。"""
    artifacts = {"present": {}, "missing": []}
    for name in ARTIFACTS:
        fname = ARTIFACT_FILES[name]
        path = Path(output_dir) / fname
        if not path.exists():
            artifacts["missing"].append(name)
            continue
        if fname.endswith(".md"):
            artifacts["present"][name] = {"text": load_text(path)}
        else:
            data = load_json(path)
            artifacts["present"][name] = {"path": str(path), "data": data, "valid": data is not None}
    return artifacts


def _ids(records, key="id"):
    out = set()
    if isinstance(records, dict):
        records = records.get("terms") or records.get("pending") or records.get("sources") \
            or records.get("evidence") or records.get("changes") or records.get("entries") or []
    if isinstance(records, list):
        for r in records:
            if isinstance(r, dict) and r.get(key):
                out.add(str(r.get(key)))
    return out


# ---------------------------------------------------------------------------
# 证据溯源校验：locator + 逐字 quote + 三向引用闭合
# ---------------------------------------------------------------------------
def validate_evidence(output_dir: str, work_dir: str) -> dict:
    art = collect_artifacts(output_dir)
    rep = {"ok": True, "errors": [], "warnings": [], "counts": {}}

    def _data(name):
        p = art["present"].get(name)
        return (p or {}).get("data") if p else None

    terms = _data("terms") or {}
    pending = _data("pending") or {}
    sources = _data("sources") or {}
    evidence = _data("evidence") or {}
    changes = _data("changes") or {}

    term_records = terms.get("terms", terms) if isinstance(terms, dict) else terms
    pend_records = pending.get("pending", pending) if isinstance(pending, dict) else pending
    src_records = sources.get("sources", sources) if isinstance(sources, dict) else sources
    ev_records = evidence.get("evidence", evidence) if isinstance(evidence, dict) else evidence
    ch_records = changes.get("changes", changes) if isinstance(changes, dict) else changes

    term_ids = _ids(term_records)
    pend_ids = _ids(pend_records)
    src_ids = _ids(src_records)
    ev_ids = _ids(ev_records)
    rep["counts"] = {
        "terms": len(term_ids), "pending": len(pend_ids),
        "sources": len(src_ids), "evidence": len(ev_ids), "changes": len(_ids(ch_records)),
    }

    # 1) 每条 evidence：id 唯一、source_id 闭合、locator+quote 齐备、term 关联闭合
    seen_ev = set()
    for i, ev in enumerate(ev_records or []):
        if not isinstance(ev, dict):
            rep["errors"].append("evidence[%d] 非对象" % i)
            continue
        eid = ev.get("id")
        if not eid:
            rep["errors"].append("evidence[%d] 缺 id" % i)
            continue
        if eid in seen_ev:
            rep["errors"].append("evidence id 重复: %s" % eid)
        seen_ev.add(str(eid))
        if ev.get("source_id") not in src_ids and ev.get("source_id") is not None:
            rep["errors"].append("evidence[%s] source_id 悬空: %s" % (eid, ev.get("source_id")))
        if not (ev.get("locator") or ev.get("location")):
            rep["errors"].append("evidence[%s] 缺 locator" % eid)
        quote = (ev.get("quote") or "").strip()
        if not quote:
            rep["errors"].append("evidence[%s] 缺逐字 quote" % eid)
        for tid in (ev.get("term_ids") or []):
            if str(tid) not in term_ids and str(tid) not in pend_ids:
                rep["errors"].append("evidence[%s] term_id 悬空: %s" % (eid, tid))

    # 2) 每条 term：evidence_ids 闭合（pending 状态可暂缺，但须写入 pending 表）
    for t in term_records or []:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tid = str(t.get("id"))
        if t.get("status") in ("pending", "deprecated"):
            continue
        eids = t.get("evidence_ids") or []
        if not eids:
            rep["warnings"].append("term[%s] 无 evidence_ids" % tid)
        for eid in eids:
            if str(eid) not in ev_ids:
                rep["errors"].append("term[%s] evidence_id 悬空: %s" % (tid, eid))

    # 3) 每条 pending：必须有原因
    for p in pend_records or []:
        if not isinstance(p, dict):
            continue
        if not p.get("reason"):
            rep["errors"].append("pending[%s] 缺 reason" % p.get("id", "?"))
        elif p.get("reason") not in PENDING_REASONS:
            rep["warnings"].append("pending[%s] reason 非标准值: %s" % (p.get("id", "?"), p.get("reason")))

    # 4) sources：必要字段与阅读范围
    for s in src_records or []:
        if not isinstance(s, dict):
            continue
        sid = s.get("id", "?")
        for f in ("title",):
            if not s.get(f):
                rep["errors"].append("source[%s] 缺 %s" % (sid, f))
        if s.get("doi") == "":
            rep["warnings"].append("source[%s] DOI 为空字符串，应写 unknown 或不填" % sid)

    rep["ok"] = not rep["errors"]
    write_json(str(Path(work_dir) / "evidence_report.json"), rep)
    return rep


# ---------------------------------------------------------------------------
# 一致性检查：产物齐备、编号唯一、状态诚实、待核标记覆盖
# ---------------------------------------------------------------------------
def check_consistency(output_dir: str, work_dir: str) -> dict:
    art = collect_artifacts(output_dir)
    rep = {"ok": True, "errors": [], "warnings": [], "missing": list(art["missing"])}

    for name in art["missing"]:
        rep["errors"].append("产物缺失: %s.json" % name if name != "summary" else "产物缺失: summary.md")
    for name, item in art["present"].items():
        if name != "summary" and item.get("valid") is False:
            rep["errors"].append("%s 不是合法 JSON" % name)

    # 编号唯一与状态值合法
    def _records(data, key):
        if isinstance(data, dict):
            return data.get(key, [])
        return data or []

    for name, key, status_enum in (
        ("terms", "terms", TERM_STATUSES | REVIEW_STATUSES),
        ("pending", "pending", PENDING_REASONS),
        ("sources", "sources", READING_STATES),
        ("evidence", "evidence", READING_STATES),
        ("changes", "changes", None),
    ):
        data = (art["present"].get(name) or {}).get("data")
        recs = _records(data, key)
        seen = set()
        for r in recs:
            if not isinstance(r, dict):
                continue
            rid = r.get("id")
            if not rid:
                rep["errors"].append("%s 中存在缺 id 的记录" % name)
                continue
            if str(rid) in seen:
                rep["errors"].append("%s id 重复: %s" % (name, rid))
            seen.add(str(rid))

    # terms 的 collected 状态需有 review_status
    terms_data = (art["present"].get("terms") or {}).get("data") or {}
    for t in _records(terms_data, "terms"):
        if isinstance(t, dict) and t.get("status") == "collected" and not t.get("review_status"):
            rep["warnings"].append("term[%s] status=collected 但缺 review_status" % t.get("id", "?"))

    # changes 需要有修改前后值与依据
    ch_data = (art["present"].get("changes") or {}).get("data") or {}
    for c in _records(ch_data, "changes"):
        if not isinstance(c, dict):
            continue
        if not c.get("before") and not c.get("after"):
            rep["warnings"].append("change[%s] 缺 before/after" % c.get("id", "?"))
        if not c.get("reason"):
            rep["errors"].append("change[%s] 缺修改依据 reason" % c.get("id", "?"))

    # run-log 有步骤记录
    rl = (art["present"].get("run_log") or {}).get("data") or {}
    if rl and not rl.get("steps"):
        rep["warnings"].append("run-log 无 steps 记录")

    rep["ok"] = not rep["errors"]
    write_json(str(Path(work_dir) / "check_report.json"), rep)
    return rep


# ---------------------------------------------------------------------------
# 合并收口：回填 sources/uncertainty/pending_human/change_log，诚实定状态
# ---------------------------------------------------------------------------
def merge_reports(result_path: str, output_dir: str, work_dir: str) -> dict:
    result = load_json(result_path, default={})
    ev_rep = load_json(str(Path(work_dir) / "evidence_report.json"), default={})
    chk_rep = load_json(str(Path(work_dir) / "check_report.json"), default={})
    art = collect_artifacts(output_dir)

    # 更新 outputs 状态与数量，使 result.json 与实际产物一致
    outputs = result.get("outputs") or {}
    for name, item in art["present"].items():
        if name in outputs:
            outputs[name]["status"] = "present"
            if name != "summary":
                data = item.get("data")
                recs = None
                if isinstance(data, dict):
                    key = {"terms": "terms", "pending": "pending", "sources": "sources",
                           "evidence": "evidence", "changes": "changes", "run_log": "entries"}.get(name)
                    recs = data.get(key, [])
                elif isinstance(data, list):
                    recs = data
                outputs[name]["count"] = len(recs) if isinstance(recs, list) else None
    result["outputs"] = outputs

    # 回填 sources：来自 sources.json 的条目摘要
    src_data = (art["present"].get("sources") or {}).get("data") or {}
    src_recs = src_data.get("sources", src_data) if isinstance(src_data, dict) else src_data
    result["sources"] = [
        {"source_id": s.get("id"), "title": s.get("title"), "reading_status": s.get("status") or s.get("reading_status")}
        for s in (src_recs or []) if isinstance(s, dict)
    ]

    # 回填 uncertainty：来自 pending 原因 + 报告中的 errors/warnings 摘要
    uncertainty = []
    pend_data = (art["present"].get("pending") or {}).get("data") or {}
    pend_recs = pend_data.get("pending", pend_data) if isinstance(pend_data, dict) else pend_data
    for p in (pend_recs or []):
        if isinstance(p, dict):
            uncertainty.append({
                "type": "pending",
                "item": p.get("zh") or p.get("en") or p.get("id"),
                "reason": p.get("reason"),
                "detail": p.get("detail"),
            })
    for e in (ev_rep.get("errors") or []):
        uncertainty.append({"type": "evidence_error", "detail": e})
    for e in (chk_rep.get("errors") or []):
        uncertainty.append({"type": "check_error", "detail": e})
    result["uncertainty"] = uncertainty

    # pending_human：需要人工决策的项
    pending_human = []
    for p in (pend_recs or []):
        if isinstance(p, dict) and p.get("next_action"):
            pending_human.append({"item": p.get("zh") or p.get("en") or p.get("id"),
                                  "reason": p.get("reason"), "next_action": p.get("next_action")})
    result["pending_human"] = pending_human

    # change_log 追加
    logs = result.get("change_log") or []
    logs.append({"ts": now_iso(), "step": "merge",
                 "note": "evidence_ok=%s check_ok=%s missing=%s" % (
                     ev_rep.get("ok"), chk_rep.get("ok"), ",".join(chk_rep.get("missing", [])))})
    result["change_log"] = logs

    # 状态提升：仅当七产物齐备、无证据悬空、无一致性错误时才是 complete
    if (result.get("status") in ("partial", None)
            and not art["missing"]
            and ev_rep.get("ok") and chk_rep.get("ok")
            and not result.get("errors")):
        result["status"] = "complete"
    elif result.get("status") not in ("insufficient_evidence", "input_error", "failed"):
        result["status"] = "partial"

    result["runtime"] = result.get("runtime") or {}
    result["runtime"]["finished_at"] = now_iso()
    write_json(result_path, result)
    return result


# ---------------------------------------------------------------------------
# 最小自检：空输入、坏 JSON、正常夹具三路全流程，退出码由调用方决定
# ---------------------------------------------------------------------------
def selfcheck() -> dict:
    rep = {"ok": True, "checks": []}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        # (1) 空输入目录
        empty_in, empty_out, empty_work = base / "e_in", base / "e_out", base / "e_work"
        empty_in.mkdir()
        r = bootstrap(str(empty_in), str(empty_out), str(empty_work))
        rep["checks"].append(("empty_input", r.get("status") == "insufficient_evidence"
                              and (empty_out / "result.json").exists()))

        # (2) 坏 JSON case
        bad_in, bad_out, bad_work = base / "b_in", base / "b_out", base / "b_work"
        bad_in.mkdir()
        (bad_in / "case.json").write_text("{ not valid json", encoding="utf-8")
        r = bootstrap(str(bad_in), str(bad_out), str(bad_work))
        rep["checks"].append(("bad_json", r.get("status") == "input_error"
                              and (bad_out / "result.json").exists()))

        # (3) 正常夹具：建一个最小合法术语表并走 evidence→check→merge
        ok_in, ok_out, ok_work = base / "o_in", base / "o_out", base / "o_work"
        ok_in.mkdir()
        (ok_in / "case.json").write_text(json.dumps({
            "case_id": "C02", "id": "C02", "domain": "测试领域",
            "brief": "测试", "target_count": 1,
        }), encoding="utf-8")
        (ok_in / "task.md").write_text("# 测试任务\n", encoding="utf-8")
        (ok_in / "brief.json").write_text(json.dumps({"topics": ["测试概念"]}), encoding="utf-8")

        bootstrap(str(ok_in), str(ok_out), str(ok_work))
        write_json(str(ok_out / "sources.json"), {"sources": [
            {"id": "S1", "title": "测试文献", "year": 2026, "status": "read", "reading_status": "read"}]})
        write_json(str(ok_out / "evidence.json"), {"evidence": [
            {"id": "E1", "source_id": "S1", "locator": "p1", "quote": "逐字引文", "term_ids": ["T1"]}]})
        write_json(str(ok_out / "terms.json"), {"terms": [
            {"id": "T1", "zh": "测试术语", "en": "test term", "subfield": "测试",
             "definition_zh": "定义", "usage_boundary": "边界", "aliases": [],
             "evidence_ids": ["E1"], "status": "collected", "review_status": "to_verify"}]})
        write_json(str(ok_out / "pending.json"), {"pending": []})
        write_json(str(ok_out / "changes.json"), {"changes": [
            {"id": "C1", "type": "add", "before": None, "after": {"id": "T1"}, "reason": "新增"}]})
        write_json(str(ok_out / "run-log.json"), {"steps": [{"step": "init", "note": "测试"}]})
        write_text(str(ok_out / "summary.md"), "# 摘要\n测试通过。\n")

        ev = validate_evidence(str(ok_out), str(ok_work))
        chk = check_consistency(str(ok_out), str(ok_work))
        merged = merge_reports(str(ok_out / "result.json"), str(ok_out), str(ok_work))
        rep["checks"].append(("full_pipeline", ev.get("ok") and chk.get("ok")
                              and merged.get("status") == "complete"))

        rep["ok"] = all(ok for _, ok in rep["checks"])
    return rep
