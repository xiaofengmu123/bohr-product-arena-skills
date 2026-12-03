#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。本模块不做科研判断，
只负责：输入发现与骨架落盘、术语/证据/来源结构校验、跨文件一致性检查、
报告合并与最小夹具自检。术语内容由调用本 Skill 的 Agent 依据材料产出。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

# ---------------------------------------------------------------------------
# 常量：固定附加字段与状态取值
# ---------------------------------------------------------------------------
RESULT_EXTRA_FIELDS = [
    "case_id",
    "status",
    "deliverables",
    "sources",
    "uncertainty",
    "pending_human",
    "change_log",
    "errors",
    "degradations",
    "runtime",
]

# 任务说明中的示范产物结构；output_contract 未给出时作为默认回填键。
DEFAULT_DELIVERABLE_FIELDS = [
    "terms",
    "pending",
    "sources",
    "evidence",
    "changes",
    "run_log",
    "summary",
]

VALID_STATUS = {
    "complete",
    "partial",
    "insufficient_evidence",
    "input_error",
    "failed",
}

VALID_READING_STATUS = {
    "read",
    "unread",
    "missing",
    "access_failed",
    "concept_mismatch",
}

# 术语表条目的关键字段（用于结构校验，非强制全部存在）
TERM_KEY_FIELDS = [
    "term_id", "zh", "en", "subfield", "definition_zh", "definition_en",
    "usage_boundary", "aliases", "evidence_ids", "status",
]
EVIDENCE_KEY_FIELDS = ["evidence_id", "source_id", "locator", "quote", "term_ids"]
SOURCE_KEY_FIELDS = ["source_id", "title", "language", "reading_status", "actual_reading_range"]

MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 单材料 2MB 上限


# ---------------------------------------------------------------------------
# 基础 IO：容错读取（BOM / 坏编码 / 坏 JSON 均不崩溃）
# ---------------------------------------------------------------------------
def _read_bytes(path, limit=MAX_MATERIAL_BYTES):
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, "missing", None
    if size > limit:
        return None, "too_large", size
    try:
        with open(path, "rb") as f:
            data = f.read()
        return data, "ok", size
    except OSError as e:
        return None, "access_failed", str(e)


def read_text(path, limit=MAX_MATERIAL_BYTES):
    """返回 (text, status, detail)；坏编码时按 latin-1 兜底，不抛异常。"""
    data, status, detail = _read_bytes(path, limit)
    if status != "ok":
        return None, status, detail
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), "ok", len(data)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1", errors="replace"), "ok", len(data)


def read_json(path):
    """容错读 JSON；坏 JSON 返回 None，绝不抛异常。"""
    text, status, detail = read_text(path)
    if status != "ok":
        return None, status, detail
    try:
        return json.loads(text), "ok", len(text)
    except (ValueError, TypeError) as e:
        return None, "bad_json", str(e)


def write_json(path, obj):
    """写 JSON，父目录自动创建；失败返回 False。"""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def stable_id(text, prefix="T"):
    """由文本生成稳定短 ID；同文本同 ID，保证可复现。"""
    h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
    return "%s-%s" % (prefix, h.upper())


# ---------------------------------------------------------------------------
# 输入发现：扫描目录，不假设固定文件名/键名
# ---------------------------------------------------------------------------
_IGNORED_DIRS = {".git", "__pycache__", ".parser"}


def discover_materials(input_dir):
    """递归扫描输入目录，返回材料清单。忽略输出/工作目录与大文件。"""
    items = []
    input_abs = os.path.abspath(input_dir)
    if not os.path.isdir(input_abs):
        return items
    for root, dirs, files in os.walk(input_abs):
        dirs[:] = [d for d in dirs if d not in _IGNORED_DIRS]
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, input_abs).replace(os.sep, "/")
            data, status, detail = _read_bytes(path)
            if status != "ok":
                items.append({
                    "path": rel, "status": status, "size": detail,
                    "sha256": None, "kind": None, "note": "未读取",
                })
                continue
            items.append({
                "path": rel,
                "status": "read",
                "size": detail,
                "sha256": sha256_bytes(data),
                "kind": _guess_kind(name, data),
                "note": "",
            })
    return items


def _guess_kind(name, data):
    """按扩展名与内容猜测材料种类（用于提示，不据此补造数据）。"""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".json":
        return "json"
    if ext in (".md", ".markdown"):
        return "markdown"
    if ext in (".txt", ".text"):
        return "text"
    if ext == ".pdf":
        return "pdf"
    if ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff"):
        return "image"
    if ext in (".csv", ".tsv"):
        return "table"
    if ext in (".yaml", ".yml"):
        return "yaml"
    if name in ("manifest.sha256", "LICENSES.md"):
        return "meta"
    return "other"


def detect_case_mode(items):
    """按材料文件名/内容特征判定 audit / build / maintain 三种业务模式。

    判定只做路由提示；即使判错，Agent 仍可读取 case.json 的说明人工纠正。
    """
    paths = {i["path"].split("/")[-1].lower() for i in items}
    if "change-requests.json" in paths:
        return "maintain"
    if "existing-library.json" in paths or "existing-evidence.json" in paths:
        return "audit"
    if "brief.json" in paths:
        return "build"
    return "build"


def case_id_from(input_dir):
    """从 /input/case.json 取 id/case_id；缺省用目录名。"""
    for name in ("case.json", "input.json"):
        path = os.path.join(input_dir, name)
        if os.path.isfile(path):
            obj, status, _ = read_json(path)
            if status == "ok" and isinstance(obj, dict):
                cid = obj.get("case_id") or obj.get("id")
                if cid:
                    return str(cid)
    return os.path.basename(os.path.abspath(input_dir)) or "unknown"


def load_output_contract(input_dir):
    """读取 case.json 的 output_contract；缺失时返回默认字段。"""
    path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(path):
        path = os.path.join(input_dir, "input.json")
    if os.path.isfile(path):
        obj, status, _ = read_json(path)
        if status == "ok" and isinstance(obj, dict):
            oc = obj.get("output_contract")
            if isinstance(oc, dict):
                return {k: v for k, v in oc.items()}
            if isinstance(oc, list):
                return {k: {} for k in oc if isinstance(k, str)}
    return {k: {} for k in DEFAULT_DELIVERABLE_FIELDS}


# ---------------------------------------------------------------------------
# Step 0：骨架落盘（init）
# ---------------------------------------------------------------------------
def bootstrap_result(input_dir, output_dir, work_dir):
    """落盘 /app/work/material_index.json、contract_meta.json 与
    /app/output/result.json（status=partial）。任何输入异常都写合法结果。"""
    t0 = time.time()
    report = {"ok": True, "mode": None, "materials": 0, "errors": []}

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    materials = discover_materials(input_dir)
    mode = detect_case_mode(materials)
    cid = case_id_from(input_dir)
    contract = load_output_contract(input_dir)

    # 读 task.md 说明（可选，失败不阻断）
    task_text, task_status, task_detail = read_text(os.path.join(input_dir, "task.md"))
    case_text, case_status, case_detail = read_text(os.path.join(input_dir, "case.json"))
    degradations = []
    if task_status != "ok":
        degradations.append({"file": "task.md", "status": task_status, "detail": str(task_detail)})
    if case_status != "ok":
        degradations.append({"file": "case.json", "status": case_status, "detail": str(case_detail)})
    for m in materials:
        if m.get("status") != "read":
            degradations.append({"file": m.get("path"), "status": m.get("status"),
                                 "detail": str(m.get("note") or m.get("size"))})

    material_index = {
        "case_id": cid,
        "mode": mode,
        "generated_at": now_iso(),
        "materials": materials,
        "contract": contract,
        "claims": [],
        "conflicts": [],
        "gaps": [],
    }
    contract_meta = {
        "case_id": cid,
        "mode": mode,
        "output_contract": contract,
        "task_readable": task_status == "ok",
        "case_readable": case_status == "ok",
    }

    # 空输入 / 坏输入降级
    if not materials:
        report["ok"] = False
        report["errors"].append("输入目录无可用材料")
        status = "insufficient_evidence"
    elif not (task_status == "ok" or case_status == "ok"):
        report["ok"] = False
        report["errors"].append("task.md 与 case.json 均不可读")
        status = "input_error"
    else:
        status = "partial"

    deliverables = {}
    for field in contract:
        fname = "summary.md" if field == "summary" else "%s.json" % field
        deliverables[field] = {
            "path": os.path.join(output_dir, fname),
            "produced": False,
        }

    result = {
        "case_id": cid,
        "status": status,
        "deliverables": deliverables,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{
            "ts": now_iso(),
            "step": "init",
            "note": "落盘 partial 骨架；模式=%s；材料=%d 项" % (mode, len(materials)),
        }],
        "errors": report["errors"],
        "degradations": degradations,
        "runtime": {
            "started_at": now_iso(),
            "mode": mode,
            "seconds": round(time.time() - t0, 3),
        },
    }

    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)
    write_json(os.path.join(output_dir, "result.json"), result)

    report["materials"] = len(materials)
    report["mode"] = mode
    report["material_index"] = os.path.join(work_dir, "material_index.json")
    report["result"] = os.path.join(output_dir, "result.json")
    return report


# ---------------------------------------------------------------------------
# 结构化产物读取：统一容错
# ---------------------------------------------------------------------------
def _load_list(path):
    """读 JSON 数组；文件缺失返回 None，坏 JSON 返回 ('bad_json', 详情)。"""
    if not os.path.isfile(path):
        return None, "missing", None
    obj, status, detail = read_json(path)
    if status != "ok":
        return None, status, detail
    if isinstance(obj, list):
        return obj, "ok", None
    if isinstance(obj, dict) and "items" in obj and isinstance(obj["items"], list):
        return obj["items"], "ok", None
    return None, "not_array", None


def _ids(rows, key):
    seen = set()
    for r in rows:
        if isinstance(r, dict) and r.get(key):
            seen.add(str(r.get(key)))
    return seen


# ---------------------------------------------------------------------------
# Step 3a：证据溯源校验（evidence）
# ---------------------------------------------------------------------------
def validate_evidence(draft_dir, index_path, work_dir):
    """校验术语表/证据/来源三向关联：
    - 每个 term 的 evidence_ids 都能在 evidence.json 找到；
    - 每条 evidence 有 locator + 非空 quote；
    - 无悬空 evidence_id / source_id / term_id。"""
    report = {
        "ok": True,
        "dangling_evidence_ids": [],
        "dangling_source_ids": [],
        "dangling_term_ids": [],
        "evidence_without_quote": [],
        "evidence_without_locator": [],
        "errors": [],
    }
    terms, ts, _ = _load_list(os.path.join(draft_dir, "terms.json"))
    evidence, es, _ = _load_list(os.path.join(draft_dir, "evidence.json"))
    sources, ss, _ = _load_list(os.path.join(draft_dir, "sources.json"))

    if ts == "missing" or es == "missing":
        report["ok"] = False
        report["errors"].append("terms.json 或 evidence.json 未产出")
        return report

    ev_ids = _ids(evidence, "evidence_id")
    src_ids = _ids(sources, "source_id")
    term_ids = _ids(terms, "term_id")

    for e in evidence:
        eid = str(e.get("evidence_id", ""))
        if not eid:
            report["evidence_without_quote"].append({"evidence_id": None, "issue": "缺 evidence_id"})
            continue
        if not e.get("quote") or not str(e.get("quote")).strip():
            report["evidence_without_quote"].append(eid)
        if not e.get("locator") or not str(e.get("locator")).strip():
            report["evidence_without_locator"].append(eid)
        sid = e.get("source_id")
        if sid and str(sid) not in src_ids:
            report["dangling_source_ids"].append({"evidence_id": eid, "source_id": sid})
        for tid in (e.get("term_ids") or []):
            if str(tid) not in term_ids:
                report["dangling_term_ids"].append({"evidence_id": eid, "term_id": tid})

    for t in terms:
        tid = str(t.get("term_id", ""))
        for eid in (t.get("evidence_ids") or []):
            if str(eid) not in ev_ids:
                report["dangling_evidence_ids"].append({"term_id": tid, "evidence_id": eid})

    if any([
        report["dangling_evidence_ids"], report["dangling_source_ids"],
        report["dangling_term_ids"], report["evidence_without_quote"],
        report["evidence_without_locator"],
    ]):
        report["ok"] = False

    if work_dir:
        write_json(os.path.join(work_dir, "report_evidence.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 3b：一致性检查（check）
# ---------------------------------------------------------------------------
def check_consistency(draft_dir, index_path=None, work_dir=None, result_path=None):
    """章节/表间一致性三查：
    1. 术语 ID 唯一且稳定；重复词形合并须有 changes.json 记录去向；
    2. 待补证表每项有 reason；来源 reading_status 合法；
    3. changes.json 每项含 before/after，关联的 term_id 存在。"""
    report = {
        "ok": True,
        "duplicate_term_ids": [],
        "pending_without_reason": [],
        "changes_without_before_after": [],
        "changes_dangling_term": [],
        "invalid_reading_status": [],
        "unused_evidence": [],
        "errors": [],
    }
    terms, ts, _ = _load_list(os.path.join(draft_dir, "terms.json"))
    pending, ps, _ = _load_list(os.path.join(draft_dir, "pending.json"))
    sources, ss, _ = _load_list(os.path.join(draft_dir, "sources.json"))
    evidence, es, _ = _load_list(os.path.join(draft_dir, "evidence.json"))
    changes, cs, _ = _load_list(os.path.join(draft_dir, "changes.json"))

    if ts != "ok":
        report["ok"] = False
        report["errors"].append("terms.json 缺失或不可读")

    # 1. 术语 ID 唯一
    seen = {}
    for t in (terms or []):
        tid = str(t.get("term_id", ""))
        if not tid:
            continue
        if tid in seen:
            report["duplicate_term_ids"].append(tid)
        seen[tid] = True

    term_ids = set(seen)

    # 2. pending 每项有 reason
    for p in (pending or []):
        if not p.get("reason") or not str(p.get("reason")).strip():
            report["pending_without_reason"].append(p.get("pending_id") or p.get("candidate_zh"))

    # 3. sources reading_status 合法
    for s in (sources or []):
        rs = s.get("reading_status")
        if rs is not None and rs not in VALID_READING_STATUS:
            report["invalid_reading_status"].append(
                {"source_id": s.get("source_id"), "reading_status": rs}
            )

    # 4. changes 完整性
    for c in (changes or []):
        cid = c.get("change_id", "")
        if "before" not in c or "after" not in c:
            report["changes_without_before_after"].append(cid)
        if c.get("term_id") and str(c.get("term_id")) not in term_ids:
            report["changes_dangling_term"].append(
                {"change_id": cid, "term_id": c.get("term_id")}
            )

    # 5. 未使用证据提示（不作为失败，只提示可清理）
    if es == "ok":
        used = set()
        for t in (terms or []):
            for eid in (t.get("evidence_ids") or []):
                used.add(str(eid))
        for e in evidence:
            if str(e.get("evidence_id")) not in used:
                report["unused_evidence"].append(e.get("evidence_id"))

    if any([
        report["duplicate_term_ids"], report["pending_without_reason"],
        report["changes_without_before_after"], report["changes_dangling_term"],
        report["invalid_reading_status"],
    ]) or (ts != "ok"):
        report["ok"] = False

    if work_dir:
        write_json(os.path.join(work_dir, "report_check.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 4：合并报告（merge）
# ---------------------------------------------------------------------------
def merge_reports(result_path, work_dir):
    """把 evidence/check 报告合并回 result.json，自动回填
    sources/uncertainty/version_limits，并按规则提升状态。"""
    if not os.path.isfile(result_path):
        return {"ok": False, "errors": ["result.json 不存在"]}
    result, status, detail = read_json(result_path)
    if status != "ok":
        return {"ok": False, "errors": ["result.json 不可读: %s" % detail]}
    if not isinstance(result, dict):
        return {"ok": False, "errors": ["result.json 顶层不是对象"]}

    ev, es, _ = read_json(os.path.join(work_dir, "report_evidence.json"))
    chk, cs, _ = read_json(os.path.join(work_dir, "report_check.json"))

    uncertainty = list(result.get("uncertainty") or [])
    if es == "ok" and ev:
        for eid in ev.get("evidence_without_quote", []):
            uncertainty.append({"type": "evidence_no_quote", "id": eid})
        for eid in ev.get("evidence_without_locator", []):
            uncertainty.append({"type": "evidence_no_locator", "id": eid})
    if cs == "ok" and chk:
        for p in chk.get("pending_without_reason", []):
            uncertainty.append({"type": "pending_no_reason", "id": p})

    result["uncertainty"] = uncertainty

    # 按实际落盘情况回填 deliverables.produced，避免依赖手工标注。
    output_dir = os.path.dirname(os.path.abspath(result_path))
    deliverables = result.get("deliverables") or {}
    for field, meta in deliverables.items():
        if not isinstance(meta, dict):
            continue
        fname = "summary.md" if field == "summary" else "%s.json" % field
        if os.path.isfile(os.path.join(output_dir, fname)):
            meta["produced"] = True
            meta["path"] = os.path.join(output_dir, fname)

    # 状态提升规则：无悬空、无缺 quote/locator、无 pending 缺 reason，
    # 且 deliverables 已产出，才提升为 complete。
    ev_clean = (es == "ok" and ev.get("ok")) or es in ("missing",)
    chk_clean = (cs == "ok" and chk.get("ok")) or cs in ("missing",)
    produced_all = bool(deliverables) and all(
        isinstance(v, dict) and v.get("produced") for v in deliverables.values()
    )
    if ev_clean and chk_clean and produced_all:
        result["status"] = "complete"

    result["change_log"] = (result.get("change_log") or []) + [{
        "ts": now_iso(),
        "step": "merge",
        "note": "合并 evidence/check 报告；status=%s" % result.get("status"),
    }]
    result["runtime"] = result.get("runtime") or {}
    result["runtime"]["merged_at"] = now_iso()

    write_json(result_path, result)
    return {"ok": True, "status": result.get("status"), "result": result_path}


# ---------------------------------------------------------------------------
# 自检：最小夹具走全流程（init→evidence→check→merge）
# ---------------------------------------------------------------------------
def selfcheck():
    """在临时目录构造最小夹具，跑 init/evidence/check/merge 全流程。"""
    import tempfile

    base = tempfile.mkdtemp(prefix="termlib_selfcheck_")
    input_dir = os.path.join(base, "input")
    output_dir = os.path.join(base, "output")
    work_dir = os.path.join(base, "work")
    os.makedirs(input_dir)

    case = {"id": "SC-001", "output_contract": {
        "terms": {}, "pending": {}, "sources": {}, "evidence": {},
        "changes": {}, "run_log": {}, "summary": {},
    }}
    with open(os.path.join(input_dir, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 自检任务\n")
    with open(os.path.join(input_dir, "existing-library.json"), "w", encoding="utf-8") as f:
        json.dump([{"term_id": "T-OLD", "zh": "旧词"}], f, ensure_ascii=False)

    rep = bootstrap_result(input_dir, output_dir, work_dir)

    # 写最小产物
    terms = [{
        "term_id": "T-001", "zh": "比表面积", "en": "specific surface area",
        "subfield": "孔结构表征", "definition_zh": "单位质量材料的表面积",
        "usage_boundary": "仅限固-气界面", "aliases": ["SSA"],
        "evidence_ids": ["E-001"], "status": "collected",
    }]
    evidence = [{
        "evidence_id": "E-001", "source_id": "S-001",
        "locator": "existing-library.json#0", "quote": "旧词",
        "term_ids": ["T-001"],
    }]
    sources = [{
        "source_id": "S-001", "title": "自检来源", "language": "zh",
        "reading_status": "read", "actual_reading_range": "全部",
    }]
    pending = [{"pending_id": "P-001", "candidate_zh": "待核词", "reason": "仅一处"}]
    changes = [{"change_id": "C-001", "term_id": "T-001",
                "field": "en", "before": "", "after": "specific surface area"}]
    run_log = [{"case_id": "SC-001", "steps": ["init", "write"]}]
    write_json(os.path.join(output_dir, "terms.json"), terms)
    write_json(os.path.join(output_dir, "evidence.json"), evidence)
    write_json(os.path.join(output_dir, "sources.json"), sources)
    write_json(os.path.join(output_dir, "pending.json"), pending)
    write_json(os.path.join(output_dir, "changes.json"), changes)
    write_json(os.path.join(output_dir, "run_log.json"), run_log)
    with open(os.path.join(output_dir, "summary.md"), "w", encoding="utf-8") as f:
        f.write("# 自检摘要\n")

    ev = validate_evidence(output_dir, os.path.join(work_dir, "material_index.json"), work_dir)
    chk = check_consistency(output_dir, None, work_dir, os.path.join(output_dir, "result.json"))

    mg = merge_reports(os.path.join(output_dir, "result.json"), work_dir)

    ok = bool(rep.get("ok")) and bool(ev.get("ok")) and bool(chk.get("ok")) and bool(mg.get("ok"))
    return {
        "ok": ok,
        "bootstrap": rep,
        "evidence": ev.get("ok"),
        "check": chk.get("ok"),
        "merge": mg.get("ok"),
        "final_status": mg.get("status"),
    }
