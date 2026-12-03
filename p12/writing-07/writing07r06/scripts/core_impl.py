#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研写作·边界识别 Skill 的共享实现（纯标准库）。

本模块不生成科研内容，只负责四件事：
  1) 发现并容错读取 /input 下的 case/task/materials；
  2) 落盘"先跑通再精修"的 partial 骨架（result.json + 中间表示模板）；
  3) 校验中间表示（boundary_model.json / delivery_plan.json）的完整性与证据溯源；
  4) 把校验报告合并回 result.json，并把状态诚实地提升/保留。

设计取舍（与纯"事实溯源写作"包的区别）：
  以"轮次边界模型"为第一类中间产物——每一轮先把 动作/对象/版本/范围/用途 显式写出并
  逐项挂 locator+quote 证据，再决定交付；同一轮的多用途交付（引文、忠实译本、投稿改稿）
  拆成独立 deliverable 逐件判定，禁止用单一"本轮开/关"开关合并。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

VALID_STATUS = {
    "complete", "partial", "insufficient_evidence", "input_error", "failed",
}

VALID_ACTIONS = {
    "draft",            # 起草：允许按要求介入
    "revise_clean",     # 清稿：允许清理无据退让/防御性表达
    "faithful_translate",  # 忠实翻译：保留全部内容与判断，不清理
    "verbatim_quote",   # 原样摘录：逐字引用，不改写
    "judge_only",       # 仅判断：不产出改写稿
    "mixed",            # 同一轮含多种用途交付，逐件分判
}

VALID_DECISIONS = {"proceed", "clarify"}

VALID_KINDS = {
    "faithful_translate", "verbatim_quote", "clean_draft",
    "judgment", "revise", "quote",
}

# result.json 的最小外层字段：题目英文摘要给出的统一外层 + 定向清单要求的可复核字段
RESULT_REQUIRED_KEYS = [
    "case_id", "status", "result", "evidence",
    "uncertainties", "uncertainty", "sources",
    "pending_human", "change_log",
]

# 材料索引允许识别的文件类型（用于 kind 标注，不据此补造内容）
KIND_BY_EXT = {
    ".md": "markdown", ".txt": "text", ".json": "json",
    ".pdf": "pdf", ".docx": "office", ".doc": "office",
    ".xlsx": "office", ".pptx": "office", ".csv": "csv",
}

SIZE_LIMIT = 2 * 1024 * 1024  # 2MB：超限材料跳过并记录，不崩溃


# --------------------------------------------------------------------------
# 基础 I/O（容错）
# --------------------------------------------------------------------------

def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def read_text(path, size_limit=SIZE_LIMIT):
    """按 utf-8-sig 优先读取，降级到 gb18030/latin-1；超限返回 None。"""
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    if os.path.getsize(path) > size_limit:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def read_json(path):
    """读取 JSON，失败返回 None 而非抛异常。"""
    if not os.path.isfile(path):
        return None
    text = read_text(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None


def write_json(path, obj):
    """原子写入：先写临时文件再替换，避免中途异常留下半截文件。"""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------

def discover_case_file(input_dir):
    """优先 /input/case.json，其次 /input/input.json；否则返回 None（不猜材料）。"""
    for name in ("case.json", "input.json"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            return p
    return None


def discover_task_file(input_dir):
    """优先 /input/task.md，其次 task-instruction.txt，再退到任意顶层 .md。"""
    for name in ("task.md", "task-instruction.txt"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            return p
    for fn in sorted(os.listdir(input_dir)):
        p = os.path.join(input_dir, fn)
        if os.path.isfile(p) and fn.lower().endswith(".md"):
            return p
    return None


def _is_hidden(name):
    return name.startswith(".")


def discover_materials(input_dir, case_file, task_file):
    """收集 input_dir 下除 case/task 之外的所有文件，含 materials/ 子目录。"""
    excluded = {os.path.abspath(p) for p in (case_file, task_file) if p}
    items = []
    for dirpath, dirnames, filenames in os.walk(input_dir):
        dirnames[:] = [d for d in dirnames if not _is_hidden(d)]
        for fn in filenames:
            if _is_hidden(fn):
                continue
            p = os.path.join(dirpath, fn)
            if os.path.abspath(p) in excluded:
                continue
            items.append(p)
    return sorted(items)


def _kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    return KIND_BY_EXT.get(ext, "other")


def build_material_index(materials):
    index = {"materials": [], "skipped": []}
    for p in materials:
        try:
            size = os.path.getsize(p)
        except OSError as exc:
            index["skipped"].append({"path": p, "reason": "stat_error", "detail": str(exc)})
            continue
        if size > SIZE_LIMIT:
            index["skipped"].append({"path": p, "reason": "size_limit", "size": size})
            continue
        try:
            digest = sha256_file(p)
        except OSError as exc:
            digest = "unknown"
            index["skipped"].append({"path": p, "reason": "hash_error", "detail": str(exc)})
        index["materials"].append({
            "path": p,
            "name": os.path.basename(p),
            "size": size,
            "sha256": digest,
            "kind": _kind_of(p),
        })
    return index


def extract_case_id(case, case_file, task_text):
    """case_id 取 case['id']/case['case_id']，再退到 case 文件名/输入目录名。"""
    if isinstance(case, dict):
        for key in ("id", "case_id"):
            v = case.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if case_file:
        base = os.path.basename(case_file)
        stem = os.path.splitext(base)[0]
        if stem not in ("case", "input"):
            return stem
    if task_text:
        m = None
        import re
        m = re.search(r"case[-_ ]?id[^\w]*(C\d\d)", task_text, re.IGNORECASE)
        if m:
            return m.group(1)
    return "unknown"


def extract_output_contract(case):
    """从 case.json 抽取 output_contract 键；缺失时用统一外层字段兜底。"""
    extra = {}
    if isinstance(case, dict):
        for key in ("output_contract", "outputContract", "output_requirements"):
            v = case.get(key)
            if isinstance(v, dict):
                for k in v.keys():
                    if isinstance(k, str) and k not in extra:
                        extra[k] = None
            elif isinstance(v, list):
                for k in v:
                    if isinstance(k, str) and k not in extra:
                        extra[k] = None
    return extra


# --------------------------------------------------------------------------
# Step 0：骨架落盘
# --------------------------------------------------------------------------

def bootstrap_result(input_dir, output_dir, work_dir):
    """前 3 分钟必做：写 result.json 骨架 + 材料索引 + 三个中间表示模板。"""
    report = {"errors": [], "degradations": [], "warnings": []}
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    case_file = discover_case_file(input_dir)
    task_file = discover_task_file(input_dir)
    materials = discover_materials(input_dir, case_file, task_file)

    case = read_json(case_file) if case_file else None
    task_text = read_text(task_file) if task_file else None

    if case is None and case_file is not None:
        report["degradations"].append({
            "item": "case_json", "detail": "case 文件无法解析或超限", "path": case_file,
        })
    if task_text is None and task_file is not None:
        report["degradations"].append({
            "item": "task_md", "detail": "task 文件无法解析或超限", "path": task_file,
        })

    case_id = extract_case_id(case, case_file, task_text or "")
    material_index = build_material_index(materials)

    # 空输入降级：无 case、无 task、无材料 → insufficient_evidence
    empty = (case is None and task_text is None and not material_index["materials"])

    contract_extra = extract_output_contract(case) if case is not None else {}
    result = {
        "case_id": case_id,
        "status": "insufficient_evidence" if empty else "partial",
        "result": None,
        "evidence": [],
        "uncertainties": [],
        "uncertainty": [],
        "sources": [],
        "pending_human": [],
        "change_log": [
            {"ts": _now(), "step": "init", "note": "落盘 partial 骨架，后续仅做增量改进"},
        ],
        "errors": report["errors"],
        "degradations": report["degradations"],
        "runtime": {"started_at": _now()},
    }
    for key, default in contract_extra.items():
        result.setdefault(key, default)

    turn_context = {
        "case_id": case_id,
        "turn_id": 0,
        "turn_label": "current",
        "request": "",
        "request_locator": "",
        "attachments": [],
        "history": [],
        "notes": [],
    }

    boundary_model = {
        "case_id": case_id,
        "turn_id": 0,
        "turn_label": "current",
        "request": "",
        "request_locator": "",
        "history_length": 0,
        "attachments": [],
        "action": "",
        "action_evidence": {"locator": "", "quote": ""},
        "objects": [],
        "intervention": {"defensive_clean": "", "verbatim_preserve": "", "reason": ""},
        "ambiguities": [],
        "decision": "",
        "decision_evidence": {"locator": "", "quote": ""},
    }

    delivery_plan = {
        "case_id": case_id,
        "turn_id": 0,
        "deliverables": [],
    }

    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    write_json(os.path.join(work_dir, "turn_context.json"), turn_context)
    write_json(os.path.join(work_dir, "boundary_model.json"), boundary_model)
    write_json(os.path.join(work_dir, "delivery_plan.json"), delivery_plan)
    write_json(os.path.join(output_dir, "result.json"), result)

    return {
        "case_id": case_id,
        "status": result["status"],
        "case_file": case_file,
        "task_file": task_file,
        "material_count": len(material_index["materials"]),
        "skipped": material_index["skipped"],
        "output_result": os.path.join(output_dir, "result.json"),
        "work_dir": work_dir,
    }


# --------------------------------------------------------------------------
# 证据校验
# --------------------------------------------------------------------------

def _evidence_ok(ev):
    if not isinstance(ev, dict):
        return False, "evidence 不是对象"
    loc = str(ev.get("locator", "") or "").strip()
    quote = str(ev.get("quote", "") or "").strip()
    if not loc:
        return False, "缺少 locator"
    if not quote:
        return False, "缺少逐字 quote"
    if len(quote) < 2:
        return False, "quote 过短，疑似未填"
    return True, ""


def _check_evidence(checks, ev, label):
    ok, msg = _evidence_ok(ev)
    checks.append({
        "id": label, "ok": ok, "level": "block" if not ok else "info",
        "detail": msg if not ok else "locator+quote 齐备",
    })
    return ok


def _collect_ambig_fields(boundary):
    fields = set()
    for amb in boundary.get("ambiguities", []):
        if isinstance(amb, dict):
            f = str(amb.get("field", "") or "").strip()
            if f:
                fields.add(f)
    return fields


def validate_boundary(work_dir, output_dir):
    """校验中间表示与 result.json 的一致性；返回 check_report。"""
    checks = []
    blocks = 0

    boundary = read_json(os.path.join(work_dir, "boundary_model.json"))
    delivery = read_json(os.path.join(work_dir, "delivery_plan.json"))
    result = read_json(os.path.join(output_dir, "result.json"))
    material_index = read_json(os.path.join(work_dir, "material_index.json"))

    # --- result.json 结构 ---
    if result is None:
        checks.append({"id": "result.exists", "ok": False, "level": "block",
                       "detail": "result.json 缺失或不可解析"})
        blocks += 1
    else:
        for key in RESULT_REQUIRED_KEYS:
            if key not in result:
                checks.append({"id": f"result.key.{key}", "ok": False, "level": "block",
                               "detail": f"缺少字段 {key}"})
                blocks += 1
        st = result.get("status")
        if st not in VALID_STATUS:
            checks.append({"id": "result.status", "ok": False, "level": "block",
                           "detail": f"status={st!r} 不在 {sorted(VALID_STATUS)}"})
            blocks += 1
        else:
            checks.append({"id": "result.status", "ok": True, "level": "info",
                           "detail": f"status={st}"})

    # --- boundary_model ---
    if boundary is None:
        checks.append({"id": "boundary.exists", "ok": False, "level": "block",
                       "detail": "boundary_model.json 缺失或不可解析"})
        blocks += 1
    else:
        action = str(boundary.get("action", "") or "").strip()
        if action not in VALID_ACTIONS:
            checks.append({"id": "boundary.action", "ok": False, "level": "block",
                           "detail": f"action={action!r} 不在 {sorted(VALID_ACTIONS)}"})
            blocks += 1
        else:
            checks.append({"id": "boundary.action", "ok": True, "level": "info",
                           "detail": f"action={action}"})

        decision = str(boundary.get("decision", "") or "").strip()
        if decision not in VALID_DECISIONS:
            checks.append({"id": "boundary.decision", "ok": False, "level": "block",
                           "detail": f"decision={decision!r} 不在 {sorted(VALID_DECISIONS)}"})
            blocks += 1
        else:
            checks.append({"id": "boundary.decision", "ok": True, "level": "info",
                           "detail": f"decision={decision}"})

        # 动作本身必须可溯源（仅判断任务也要求给出判断依据）
        _check_evidence(checks, boundary.get("action_evidence"), "boundary.action_evidence")

        ambig_fields = _collect_ambig_fields(boundary)
        objects = boundary.get("objects", [])
        if not isinstance(objects, list):
            objects = []

        if decision == "clarify":
            if not boundary.get("ambiguities"):
                checks.append({"id": "boundary.clarify.ambiguities", "ok": False,
                               "level": "block",
                               "detail": "decision=clarify 但 ambiguities 为空"})
                blocks += 1
            for amb in boundary.get("ambiguities", []):
                if isinstance(amb, dict) and (amb.get("field") and amb.get("question")):
                    checks.append({"id": f"boundary.ambig.{amb.get('field')}",
                                   "ok": True, "level": "info",
                                   "detail": f"待澄清字段 {amb.get('field')}"})
                else:
                    checks.append({"id": "boundary.ambiguity.incomplete", "ok": False,
                                   "level": "block",
                                   "detail": "澄清项缺少 field 或 question"})
                    blocks += 1
        else:  # proceed
            if action not in ("judge_only",) and not objects:
                checks.append({"id": "boundary.objects", "ok": False, "level": "block",
                               "detail": "decision=proceed 且非仅判断，但 objects 为空"})
                blocks += 1
            for i, obj in enumerate(objects):
                if not isinstance(obj, dict):
                    continue
                label = f"boundary.object.{i}"
                missing = [k for k in ("object_id", "version", "scope", "purpose")
                           if not str(obj.get(k, "") or "").strip()]
                if missing:
                    checks.append({"id": label, "ok": False, "level": "block",
                                   "detail": f"对象缺字段 {missing}"})
                    blocks += 1
                else:
                    checks.append({"id": label, "ok": True, "level": "info",
                                   "detail": f"object={obj.get('object_id')} "
                                             f"version={obj.get('version')} "
                                             f"scope={obj.get('scope')} "
                                             f"purpose={obj.get('purpose')}"})
                # 范围=span 时必须给出 spans；否则视为悬空范围
                if str(obj.get("scope", "")).strip() == "span":
                    spans = obj.get("spans")
                    if not isinstance(spans, list) or not spans:
                        checks.append({"id": f"{label}.spans", "ok": False, "level": "block",
                                       "detail": "scope=span 但未给出 spans 定位"})
                        blocks += 1
                if str(obj.get("object_id", "")).strip() not in ambig_fields:
                    _check_evidence(checks, obj.get("evidence"), f"{label}.evidence")

        # 干预模式一致性：忠实/摘录任务不得清理防御性表达
        inter = boundary.get("intervention", {})
        if isinstance(inter, dict):
            clean = str(inter.get("defensive_clean", "") or "").strip()
            if action in ("faithful_translate", "verbatim_quote") and clean not in ("", "prohibited"):
                checks.append({"id": "boundary.intervention.faithful", "ok": False,
                               "level": "block",
                               "detail": "忠实/摘录动作下 defensive_clean 必须为 prohibited"})
                blocks += 1

    # --- delivery_plan ---
    if delivery is None:
        checks.append({"id": "delivery.exists", "ok": False, "level": "block",
                       "detail": "delivery_plan.json 缺失或不可解析"})
        blocks += 1
    else:
        dels = delivery.get("deliverables", [])
        if not isinstance(dels, list) or not dels:
            checks.append({"id": "delivery.deliverables", "ok": False, "level": "block",
                           "detail": "deliverables 为空；每轮至少一条可交付项"})
            blocks += 1
        for i, d in enumerate(dels):
            if not isinstance(d, dict):
                continue
            label = f"delivery.{i}"
            kind = str(d.get("kind", "") or "").strip()
            if kind not in VALID_KINDS:
                checks.append({"id": f"{label}.kind", "ok": False, "level": "block",
                               "detail": f"kind={kind!r} 不在 {sorted(VALID_KINDS)}"})
                blocks += 1
            if kind in ("clean_draft", "revise", "faithful_translate", "verbatim_quote", "quote"):
                missing = [k for k in ("source_object", "source_version", "scope", "purpose")
                           if not str(d.get(k, "") or "").strip()]
                if missing:
                    checks.append({"id": f"{label}.fields", "ok": False, "level": "block",
                                   "detail": f"交付项缺字段 {missing}"})
                    blocks += 1
            _check_evidence(checks, d.get("evidence"), f"{label}.evidence")

    # --- case_id 一致性 ---
    cids = set()
    for obj, tag in ((result, "result"), (boundary, "boundary"),
                     (delivery, "delivery")):
        if isinstance(obj, dict) and obj.get("case_id"):
            cids.add((tag, obj.get("case_id")))
    if len({v for _, v in cids}) > 1:
        checks.append({"id": "case_id.consistency", "ok": False, "level": "block",
                       "detail": f"case_id 不一致：{sorted(cids)}"})
        blocks += 1
    else:
        checks.append({"id": "case_id.consistency", "ok": True, "level": "info",
                       "detail": "case_id 一致"})

    report = {
        "ts": _now(),
        "block_count": blocks,
        "ok": blocks == 0,
        "checks": checks,
        "material_count": len((material_index or {}).get("materials", [])),
    }
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------
# Step 4：合并报告
# --------------------------------------------------------------------------

def merge_reports(result_path, work_dir):
    """把 check_report.json 合并回 result.json，状态诚实提升/保留。"""
    result = read_json(result_path)
    if result is None:
        result = {}
    report = read_json(os.path.join(work_dir, "check_report.json"))
    if report is None:
        report = {"ok": False, "checks": [], "block_count": 1}

    block_items = [c for c in report.get("checks", []) if c.get("level") == "block" and not c.get("ok")]
    ok_items = [c for c in report.get("checks", []) if c.get("ok")]
    warn_items = [c for c in report.get("checks", []) if c.get("level") == "block" and c.get("ok")]

    # 回填不确定性：把全部 block 失败项写入 uncertainty/uncertainties
    issues = [c.get("detail", "") for c in block_items]
    result.setdefault("uncertainty", [])
    result.setdefault("uncertainties", [])
    result.setdefault("pending_human", [])
    result.setdefault("sources", [])
    result.setdefault("change_log", [])

    existing_unc = set(str(x) for x in result["uncertainty"])
    for d in issues:
        if d and d not in existing_unc:
            result["uncertainty"].append(d)
            result["uncertainties"].append(d)
    result["sources"] = list(dict.fromkeys(
        [s if isinstance(s, str) else str(s) for s in result["sources"]]
    ))

    # 状态提升：无 block 失败且主产物已产出 → complete；否则保留 partial/更差状态
    deliverable_present = bool(result.get("result"))
    current = result.get("status")
    if report.get("ok") and deliverable_present:
        if current not in ("insufficient_evidence", "input_error", "failed"):
            result["status"] = "complete"
    elif current == "complete":
        result["status"] = "partial"

    result["change_log"].append({
        "ts": _now(), "step": "merge",
        "note": f"合并校验报告：{report.get('block_count', 0)} 个阻断项，"
                f"{len(ok_items)} 项通过；status={result['status']}",
    })
    # 保留 checks 快照便于复核，不覆盖用户已写字段
    result["_last_check"] = {
        "ts": report.get("ts"),
        "block_count": report.get("block_count"),
        "ok": report.get("ok"),
    }

    write_json(result_path, result)
    return {
        "status": result["status"],
        "block_count": report.get("block_count", 0),
        "ok": report.get("ok"),
        "issues": issues,
    }


# --------------------------------------------------------------------------
# 最小夹具自检
# --------------------------------------------------------------------------

def selfcheck():
    """在临时目录跑通完整管线 + 三种降级路径，退出码 0 表示通过。"""
    import shutil
    import tempfile

    checks = []
    tmp = tempfile.mkdtemp(prefix="wbg_selftest_")

    def add(name, ok, detail=""):
        checks.append({"id": name, "ok": bool(ok), "detail": detail})

    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        os.makedirs(out)
        os.makedirs(work)

        # 1) 正常夹具：case.json + task.md + 材料
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "id": "SELFTEST",
                "output_contract": {"result": None, "evidence": [], "status": None},
            }, fh, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# 边界识别自检\n把原稿完整忠实地译成英文。\n")
        with open(os.path.join(inp, "source.txt"), "w", encoding="utf-8") as fh:
            fh.write("原稿内容，用于自检。\n")

        r0 = bootstrap_result(inp, out, work)
        add("bootstrap.status", r0["status"] in ("partial", "insufficient_evidence"),
            f"status={r0['status']}")
        add("bootstrap.case_id", r0["case_id"] == "SELFTEST", r0["case_id"])
        add("bootstrap.contract", os.path.isfile(os.path.join(out, "result.json")))

        # 写入合法中间表示
        boundary = read_json(os.path.join(work, "boundary_model.json"))
        boundary["action"] = "faithful_translate"
        boundary["decision"] = "proceed"
        boundary["action_evidence"] = {"locator": "task.md:1",
                                       "quote": "把原稿完整忠实地译成英文"}
        boundary["objects"] = [{
            "object_id": "source.txt", "version": "v1", "scope": "full",
            "purpose": "author_verification",
            "evidence": {"locator": "task.md:1", "quote": "完整忠实地译成英文"},
        }]
        boundary["intervention"] = {"defensive_clean": "prohibited",
                                    "verbatim_preserve": "required",
                                    "reason": "忠实翻译不得清理"}
        write_json(os.path.join(work, "boundary_model.json"), boundary)

        delivery = read_json(os.path.join(work, "delivery_plan.json"))
        delivery["deliverables"] = [{
            "id": "D1", "kind": "faithful_translate",
            "source_object": "source.txt", "source_version": "v1",
            "scope": "full", "purpose": "author_verification",
            "evidence": {"locator": "task.md:1", "quote": "完整忠实地译成英文"},
            "output": "main_response",
        }]
        write_json(os.path.join(work, "delivery_plan.json"), delivery)

        result = read_json(os.path.join(out, "result.json"))
        result["result"] = "This is the faithful translation."
        result["evidence"] = [{"claim_id": "turn.1.action",
                               "locator": "task.md:1",
                               "quote": "完整忠实地译成英文",
                               "support": "action=faithful_translate"}]
        result["sources"] = ["source.txt"]
        write_json(os.path.join(out, "result.json"), result)

        rep = validate_boundary(work, out)
        add("validate.ok", rep["ok"], f"blocks={rep['block_count']}")

        merged = merge_reports(os.path.join(out, "result.json"), work)
        final = read_json(os.path.join(out, "result.json"))
        add("merge.status", final["status"] == "complete", final["status"])
        add("merge.keys", all(k in final for k in RESULT_REQUIRED_KEYS))

        # 2) 坏 JSON：case.json 损坏 → 不崩溃，降级
        inp2 = os.path.join(tmp, "inp_bad")
        os.makedirs(inp2)
        with open(os.path.join(inp2, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not json ")
        r2 = bootstrap_result(inp2, os.path.join(tmp, "out_bad"), os.path.join(tmp, "w_bad"))
        add("degrade.badjson.no_crash", isinstance(r2, dict), r2.get("status"))

        # 3) 空输入 → insufficient_evidence
        inp3 = os.path.join(tmp, "inp_empty")
        os.makedirs(inp3)
        r3 = bootstrap_result(inp3, os.path.join(tmp, "out_empty"), os.path.join(tmp, "w_empty"))
        add("degrade.empty", r3["status"] == "insufficient_evidence", r3["status"])

        ok = all(c["ok"] for c in checks)
        return {"ok": ok, "checks": checks, "tmp": tmp}
    except Exception as exc:  # noqa: BLE001 — 自检失败必须显式返回
        return {"ok": False, "checks": checks,
                "error": f"{type(exc).__name__}: {exc}", "tmp": tmp}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    # 直接执行时跑自检，便于手工验证
    report = selfcheck()
    json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
    sys.exit(0 if report.get("ok") else 1)
