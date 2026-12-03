#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研写作·边界识别与任务切换 Skill 的共享实现（纯标准库）。

本模块只做确定性的事：发现输入、抽取轮次、落盘骨架、校验决策记录、合并复核报告、
跑最小夹具自检。真正的语义判断（动作/对象/版本/范围）由宿主 Agent 依 SKILL.md 完成，
Agent 把这些判断写进 result.json，本模块负责校验与收口，保证同输入两次运行产物一致。

设计取舍（相对"学术论文写作"参考包的显式差异）：
  * 面向"多轮写作对话的任务边界"，而非"单篇稿件的事实溯源"；
  * 决策单元是"轮次"与"轮内逐项"（引文 / 译本 / 改稿可并存），不是 claim 标记；
  * 以 sha256 内容指纹 + 固定字段顺序实现确定性，change_log 不用墙钟时间戳；
  * 动作使用受控词表，校验器把越界/未覆盖/悬空证据一律报为失败项。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

# 受控动作词表：动作选错是 R1 的主扣分项，词表收敛可避免"自由发挥型"动作标签。
ACTIONS = {
    "draft",            # 起草：按需介入防御性表达预防
    "revise",           # 修改：按当轮授权改写
    "clean",            # 清稿：清理多余退让/防御性表达（须有授权，且不越界）
    "faithful_translate",  # 忠实翻译：保留原意、全部内容与判断，不删否定句
    "quote_verbatim",   # 原样摘录/照录：引文、对方意见等须逐字保留
    "judge",            # 仅判断/仅答复：不改文本
    "explain",          # 概念解释：不改文本
    "clarify",          # 澄清：动作/对象/范围无法唯一确定时先问
}

# 范围受控词表（可扩展，但校验器对未知值只告警不判错）
SCOPES = {
    "whole_document", "paragraph", "sentence", "section",
    "first_sentence", "authorized_parts", "as_requested", "not_applicable",
}

STATUSES = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}

DEFAULT_CONTRACT_FIELDS = ["deliverable", "decision", "evidence", "version_limits"]
REQUIRED_OUTER_FIELDS = ["case_id", "status", "result", "evidence", "uncertainties",
                         "sources", "pending_human", "change_log"]

MAX_FILE_BYTES = 2_000_000


# --------------------------------------------------------------------------- #
# 基础 IO：容错读取，坏编码/坏 JSON 只记录不崩溃
# --------------------------------------------------------------------------- #
def read_text(path, limit=MAX_FILE_BYTES):
    """返回 (text|None, error|None)。编码按 utf-8-sig → utf-8 → gb18030 → latin-1 降级。"""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        return None, "read_error: %s" % e
    if len(data) > limit:
        return None, "too_large: %d bytes" % len(data)
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc), None
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace"), "replaced_encoding"


def load_json(path):
    """返回 (obj|None, error|None)。坏 JSON 不抛异常。"""
    txt, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(txt), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, "bad_json: %s" % e


def sha256_file(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def write_json(path, obj):
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    data = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    p.write_text(data + "\n", encoding="utf-8")


def _write_bytes(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


# --------------------------------------------------------------------------- #
# 输入发现：不假设固定文件名，固定优先级保证确定性
# --------------------------------------------------------------------------- #
def _looks_like_case(obj):
    if not isinstance(obj, dict):
        return False
    if any(k in obj for k in ("requests", "turns", "rounds", "messages", "conversation")):
        return True
    if any(k in obj for k in ("case_id", "id", "materials", "attachments")):
        return True
    return False


def discover_input(input_dir):
    inp = Path(input_dir)
    disc = {
        "input_dir": str(inp),
        "case_path": None,
        "task_path": None,
        "materials_dir": None,
        "material_files": [],
        "requests_path": None,
        "errors": [],
        "missing": [],
    }
    if not inp.exists():
        disc["errors"].append("input_dir_missing")
        return disc

    # 1) case 主输入（含轮次/材料清单）
    for name in ("case.json", "input.json"):
        p = inp / name
        if p.is_file():
            disc["case_path"] = str(p)
            break
    if disc["case_path"] is None:
        cands = sorted(str(p) for p in inp.iterdir()
                       if p.is_file() and p.suffix.lower() == ".json")
        chosen = None
        for c in cands:
            obj, err = load_json(c)
            if obj is not None and _looks_like_case(obj):
                chosen = c
                break
        if chosen is None and cands:
            chosen = cands[0]
            disc["missing"].append("case_json_not_detected_fallback_first_json")
        disc["case_path"] = chosen

    # 2) 任务说明
    for name in ("task.md", "task-instruction.txt", "task_instruction.txt", "task.txt"):
        p = inp / name
        if p.is_file():
            disc["task_path"] = str(p)
            break

    # 3) 材料目录
    for name in ("materials", "material", "attachments"):
        p = inp / name
        if p.is_dir():
            disc["materials_dir"] = str(p)
            break

    # 4) 材料文件（固定字典序，保证产物确定性）
    mdir = Path(disc["materials_dir"]) if disc["materials_dir"] else inp
    skip_names = {"case.json", "input.json", "task.md", "task.txt"}
    if mdir.exists():
        files = []
        for p in sorted(mdir.iterdir(), key=lambda x: x.name):
            if p.is_file() and p.name.lower() not in skip_names:
                files.append(str(p))
        disc["material_files"] = files

    # 5) 轮次表 requests.json
    rp = (Path(disc["materials_dir"]) / "requests.json") if disc["materials_dir"] else None
    if rp is not None and rp.is_file():
        disc["requests_path"] = str(rp)
    return disc


# --------------------------------------------------------------------------- #
# 轮次 / 材料 / 契约 抽取
# --------------------------------------------------------------------------- #
def extract_string(value):
    """把任意 JSON 值尽力取成字符串（请求文本可能是 str 或嵌套 dict）。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        for k in ("text", "content", "request", "prompt", "message", "value", "question"):
            s = extract_string(value.get(k))
            if s:
                return s
    if isinstance(value, list):
        for item in value:
            s = extract_string(item)
            if s:
                return s
    return None


def _find_turn_list(case_obj):
    if isinstance(case_obj, list):
        return case_obj
    if isinstance(case_obj, dict):
        for k in ("requests", "turns", "rounds", "messages", "conversation", "dialogue"):
            v = case_obj.get(k)
            if isinstance(v, list):
                return v
    return None


def normalize_turns(case_obj, materials_dir):
    """从 case.json 或 materials/requests.json 抽取轮次，规范化为统一结构。"""
    raw = _find_turn_list(case_obj)
    if raw is None:
        rp = Path(materials_dir) / "requests.json"
        if rp.is_file():
            obj, err = load_json(str(rp))
            if obj is not None:
                raw = _find_turn_list(obj)
    if raw is None:
        return []
    turns = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            turns.append({"turn_id": "T%02d" % (i + 1), "request": item, "attachments": []})
            continue
        if not isinstance(item, dict):
            continue
        tid = (item.get("turn_id") or item.get("id") or item.get("turn")
               or item.get("request_id") or item.get("round") or ("T%02d" % (i + 1)))
        req = extract_string(item.get("request") or item.get("text") or item.get("content")
                             or item.get("user") or item.get("prompt") or item.get("message"))
        atts = item.get("attachments") or item.get("files") or item.get("materials") or item.get("attachment") or []
        if not isinstance(atts, list):
            atts = [atts] if atts else []
        turns.append({
            "turn_id": str(tid),
            "request": req or "",
            "attachments": [str(a) for a in atts if a],
        })
    return turns


def build_material_index(disc):
    out = []
    inp = Path(disc.get("input_dir", "."))
    for p in disc.get("material_files", []):
        path = Path(p)
        h = sha256_file(p)
        size = None
        try:
            size = path.stat().st_size
        except OSError:
            pass
        txt, err = read_text(p)
        try:
            rel = str(path.relative_to(inp))
        except ValueError:
            rel = path.name
        entry = {
            "name": path.name,
            "path": rel,
            "sha256": h,
            "size": size,
            "kind": path.suffix.lstrip(".").lower() or "txt",
        }
        if txt is not None:
            entry["preview"] = txt[:300]
        if err:
            entry["error"] = err
        out.append(entry)
    return out


def extract_contract(case_obj):
    fields = list(DEFAULT_CONTRACT_FIELDS)
    raw = None
    defaults = {}
    if isinstance(case_obj, dict) and case_obj.get("output_contract"):
        raw = case_obj["output_contract"]
        if isinstance(raw, dict):
            keys = raw.get("fields") or raw.get("keys") or list(raw.keys())
            for k in keys:
                if isinstance(k, str) and k not in fields:
                    fields.append(k)
            defaults = raw.get("defaults") or {}
        elif isinstance(raw, list):
            for k in raw:
                if isinstance(k, str) and k not in fields:
                    fields.append(k)
    return {"fields": fields, "raw": raw, "defaults": defaults}


def composite_hash(disc, materials, turns):
    h = hashlib.sha256()
    h.update((disc.get("case_path") or "").encode("utf-8"))
    for m in materials:
        h.update((m.get("sha256") or "").encode("utf-8"))
        h.update((m.get("name") or "").encode("utf-8"))
    for t in turns:
        h.update((t.get("turn_id") or "").encode("utf-8"))
        h.update((t.get("request") or "").encode("utf-8"))
        for a in t.get("attachments", []):
            h.update(a.encode("utf-8"))
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# 骨架落盘（Step 0，前 3 分钟内必须完成）
# --------------------------------------------------------------------------- #
def build_skeleton(case_id, contract, disc, materials, turns):
    fields = contract.get("fields", list(DEFAULT_CONTRACT_FIELDS))
    result = {
        "case_id": case_id,
        "status": "partial",
        "result": {"decisions": []},
        "evidence": [],
        "uncertainties": [],
        "sources": [],
        "pending_human": [],
        "change_log": [{
            "step": "init",
            "note": "skeleton written; decisions not yet recorded",
            "input_hash": composite_hash(disc, materials, turns),
        }],
        "errors": list(disc.get("errors", [])),
        "degradations": list(disc.get("missing", [])),
    }
    # output_contract 全字段原样回填，缺失给 null/[]
    for f in fields:
        if f == "deliverable":
            result[f] = None
        elif f in ("decision", "version_limits", "evidence"):
            result[f] = []
        elif f not in result:
            result[f] = None
    # 与提示词字面一致的别名：uncertainty == uncertainties
    result["uncertainty"] = []
    result["version_limits"] = []
    return result


def bootstrap_result(input_dir, output_dir, work_dir):
    inp, outp, work = Path(input_dir), Path(output_dir), Path(work_dir)
    report = {"case_id": None, "status": "partial", "n_materials": 0, "n_turns": 0,
              "wrote": [], "errors": [], "degradations": []}
    try:
        outp.mkdir(parents=True, exist_ok=True)
        work.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        report["errors"].append("mkdir_failed: %s" % e)
        return report

    disc = discover_input(inp)
    report["discovery"] = disc
    report["errors"].extend(disc.get("errors", []))

    case_obj = None
    if disc.get("case_path"):
        case_obj, err = load_json(disc["case_path"])
        if err:
            report["errors"].append("case_json: %s" % err)
            report["degradations"].append("case_json_unreadable")

    case_id = None
    if isinstance(case_obj, dict):
        case_id = case_obj.get("id") or case_obj.get("case_id") or case_obj.get("caseId")
    if case_id is None and disc.get("case_path"):
        case_id = Path(disc["case_path"]).stem
    if case_id is None:
        case_id = "unknown_case"
    report["case_id"] = case_id

    materials = build_material_index(disc)
    turns = normalize_turns(case_obj, disc.get("materials_dir") or str(inp))
    contract = extract_contract(case_obj)

    ctx = {
        "case_id": case_id,
        "input_dir": str(inp),
        "discovery": disc,
        "materials": materials,
        "turns": turns,
        "contract": contract,
        "input_hash": composite_hash(disc, materials, turns),
    }
    write_json(work / "turn_context.json", ctx)
    write_json(work / "material_index.json", {"case_id": case_id, "materials": materials})
    write_json(work / "contract_meta.json", contract)

    result = build_skeleton(case_id, contract, disc, materials, turns)
    if not turns and not materials:
        result["status"] = "insufficient_evidence"
        report["status"] = "insufficient_evidence"
        result["pending_human"].append(
            {"item": "no_turns_and_no_materials", "note": "未发现轮次或材料，无法判定任务边界"}
        )
    if disc.get("case_path") and case_obj is None:
        result["status"] = "input_error"
        report["status"] = "input_error"

    write_json(outp / "result.json", result)
    report["n_materials"] = len(materials)
    report["n_turns"] = len(turns)
    report["wrote"] = [str(work / "turn_context.json"), str(work / "material_index.json"),
                       str(work / "contract_meta.json"), str(outp / "result.json")]
    return report


# --------------------------------------------------------------------------- #
# 决策记录校验（Step 3）
# --------------------------------------------------------------------------- #
def _add(check_list, cid, passed, detail=""):
    check_list.append({"id": cid, "passed": bool(passed), "detail": str(detail)})


def _resolve_deliverable(output_dir, ref):
    if ref is None:
        return None
    ref = str(ref).replace("\\", "/")
    if ref.startswith("output/"):
        ref = ref[len("output/"):]
    return Path(output_dir) / ref


def validate_result(result_path, work_dir):
    result_path = Path(result_path)
    work = Path(work_dir)
    checks, errors, warnings = [], [], []

    result, err = load_json(str(result_path))
    if result is None or not isinstance(result, dict):
        return {"ok": False, "checks": checks, "errors": ["result_json: %s" % (err or "not_dict")],
                "warnings": warnings}

    ctx, ctx_err = load_json(str(work / "turn_context.json"))
    turns = (ctx or {}).get("turns", []) if isinstance(ctx, dict) else []
    materials = (ctx or {}).get("materials", []) if isinstance(ctx, dict) else []
    known_turn_ids = {t.get("turn_id") for t in turns}
    mat_names = {m.get("name") for m in materials} | {m.get("path") for m in materials}
    output_dir = result_path.parent

    # A. 外层字段完整
    missing = [f for f in REQUIRED_OUTER_FIELDS if f not in result]
    _add(checks, "outer_fields", not missing, "missing=%s" % ",".join(missing) if missing else "ok")
    if missing:
        errors.append("outer_fields_missing: %s" % ",".join(missing))

    if result.get("status") not in STATUSES:
        errors.append("bad_status: %s" % result.get("status"))
    _add(checks, "status_valid", result.get("status") in STATUSES, result.get("status"))

    # B. 决策记录存在且为列表
    decisions = result.get("result", {}).get("decisions") if isinstance(result.get("result"), dict) else None
    _add(checks, "decisions_list", isinstance(decisions, list), type(decisions).__name__)
    if not isinstance(decisions, list):
        decisions = []
        errors.append("decisions_not_list")

    # C. 轮次覆盖：每个已知轮次至少一条决策
    covered = {d.get("turn_id") for d in decisions if isinstance(d, dict)}
    uncovered = sorted(known_turn_ids - covered)
    _add(checks, "turn_coverage", not uncovered, "uncovered=%s" % ",".join(uncovered) if uncovered else "ok")
    if uncovered:
        errors.append("uncovered_turns: %s" % ",".join(uncovered))

    extra = sorted(covered - known_turn_ids) if known_turn_ids else []
    if extra:
        warnings.append("decisions_reference_unknown_turns: %s" % ",".join(extra))

    # D. 每条决策：动作词表 / 对象 / 范围 / 澄清完整性
    seen_items = 0
    for i, d in enumerate(decisions):
        if not isinstance(d, dict):
            errors.append("decision[%d]_not_dict" % i)
            continue
        tid = d.get("turn_id", "<missing>")
        actions = d.get("action", d.get("actions"))
        if isinstance(actions, str):
            actions = [actions]
        items = d.get("items") if isinstance(d.get("items"), list) else None
        if items is not None:
            # 逐项判断结构：每个 item 一个动作
            for j, it in enumerate(items):
                if not isinstance(it, dict):
                    errors.append("%s.items[%d]_not_dict" % (tid, j))
                    continue
                act = it.get("action")
                if act not in ACTIONS:
                    errors.append("%s.items[%d].action_not_in_vocab: %s" % (tid, j, act))
                if act != "clarify" and not it.get("object"):
                    errors.append("%s.items[%d].object_missing" % (tid, j))
                seen_items += 1
        elif actions is not None:
            for a in actions:
                if a not in ACTIONS:
                    errors.append("%s.action_not_in_vocab: %s" % (tid, a))
            if "clarify" not in actions and not d.get("object"):
                errors.append("%s.object_missing" % tid)
            seen_items += 1
        else:
            errors.append("%s.no_action" % tid)

        if d.get("needs_clarification") is True and not d.get("clarification"):
            errors.append("%s.clarification_missing" % tid)

        scope = d.get("scope")
        if scope is not None and scope not in SCOPES:
            warnings.append("%s.scope_unknown: %s" % (tid, scope))

    _add(checks, "decision_schema", not any(e.endswith("_not_dict") or e.endswith("_not_in_vocab") or
                                             e.endswith("_missing") or e.endswith(".no_action")
                                             for e in errors), "items=%d" % seen_items)

    # E. 证据溯源：每条 evidence 有 locator + 逐字 quote
    evidence = result.get("evidence", [])
    _add(checks, "evidence_list", isinstance(evidence, list), type(evidence).__name__)
    bad_ev = []
    if isinstance(evidence, list):
        for i, e in enumerate(evidence):
            if not isinstance(e, dict) or not e.get("locator") or not e.get("quote"):
                bad_ev.append(i)
            elif isinstance(e.get("quote"), str) and e["quote"] in ("", "[无法解析]"):
                warnings.append("evidence[%d]_unresolved_quote" % i)
    if bad_ev:
        errors.append("evidence_missing_locator_or_quote: %s" % bad_ev)
    _add(checks, "evidence_traceable", not bad_ev, "bad=%s" % bad_ev)

    # F. 交付件存在（允许 pending 时放行）
    deliverables = result.get("deliverables", [])
    pending = result.get("pending_human", [])
    block_items = [p.get("item") for p in pending if isinstance(p, dict)] if isinstance(pending, list) else []
    _add(checks, "deliverables_list", isinstance(deliverables, list), type(deliverables).__name__)
    missing_files = []
    if isinstance(deliverables, list):
        for ref in deliverables:
            if isinstance(ref, dict):
                ref = ref.get("path") or ref.get("ref")
            if ref:
                p = _resolve_deliverable(output_dir, ref)
                if p is not None and not p.exists():
                    missing_files.append(str(ref))
    if missing_files:
        errors.append("deliverable_files_missing: %s" % ",".join(missing_files))
    _add(checks, "deliverables_exist", not missing_files, "missing=%s" % missing_files)

    # G. uncertainties 覆盖澄清/缺口标记
    unc = result.get("uncertainties", [])
    _add(checks, "uncertainties_list", isinstance(unc, list), type(unc).__name__)

    # H. sources 可回溯：指向已知材料或轮次
    sources = result.get("sources", [])
    bad_src = []
    if isinstance(sources, list):
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                bad_src.append(i)
                continue
            loc = s.get("locator") or s.get("path") or ""
            if loc and not any((x in loc or x == loc) for x in (mat_names | known_turn_ids)):
                warnings.append("source[%d]_locator_unknown: %s" % (i, loc))
    _add(checks, "sources_list", isinstance(sources, list), type(sources).__name__)

    ok = not errors and not block_items and seen_items >= len(known_turn_ids) if known_turn_ids else not errors
    return {"ok": ok, "checks": checks, "errors": errors, "warnings": warnings}


# --------------------------------------------------------------------------- #
# 合并复核报告（Step 4）
# --------------------------------------------------------------------------- #
def merge_reports(result_path, work_dir):
    result_path = Path(result_path)
    work = Path(work_dir)
    rep, err = load_json(str(work / "check_report.json"))
    result, rerr = load_json(str(result_path))
    if result is None or not isinstance(result, dict):
        return {"ok": False, "error": "result_json: %s" % (rerr or "not_dict")}

    ctx, _ = load_json(str(work / "turn_context.json"))
    turns = (ctx or {}).get("turns", []) if isinstance(ctx, dict) else []
    known = {t.get("turn_id") for t in turns}
    decisions = result.get("result", {}).get("decisions", [])
    covered = {d.get("turn_id") for d in decisions if isinstance(d, dict)}

    rep = rep or {}
    errors = rep.get("errors", [])
    warnings = rep.get("warnings", [])

    # 把失败项/告警写进 uncertainties（去重）
    existing = set()
    for u in result.get("uncertainties", []):
        if isinstance(u, dict) and u.get("item"):
            existing.add(u["item"])
    for e in errors:
        item = "check:%s" % e
        if item not in existing:
            result.setdefault("uncertainties", []).append({"item": item, "note": e})
            existing.add(item)
    for w in warnings:
        item = "check:%s" % w
        if item not in existing:
            result.setdefault("uncertainties", []).append({"item": item, "note": w})

    # 变更留痕（step 固定序号，无墙钟时间戳 → 可复现）
    step_no = len(result.get("change_log", [])) + 1
    result.setdefault("change_log", []).append({
        "step": "merge%02d" % step_no,
        "note": "merged check report; errors=%d warnings=%d" % (len(errors), len(warnings)),
        "ok": bool(rep.get("ok")),
    })

    # 状态提升：仅当无失败、无阻断待人工项、轮次全覆盖、交付件存在
    all_covered = bool(known) and known <= covered
    pending = result.get("pending_human", [])
    block_items = [p.get("item") for p in pending if isinstance(p, dict)] if isinstance(pending, list) else []
    if result.get("status") in ("insufficient_evidence", "input_error", "failed"):
        pass  # 保持诚实状态
    elif rep.get("ok") is True and all_covered and not block_items:
        result["status"] = "complete"
    else:
        result["status"] = "partial"

    # uncertainty 别名保持一致
    result["uncertainty"] = result.get("uncertainties", [])
    write_json(result_path, result)
    return {"ok": True, "status": result["status"],
            "errors_merged": len(errors), "warnings_merged": len(warnings)}


# --------------------------------------------------------------------------- #
# 最小夹具自检：空目录 / 坏 JSON / 缺输入 / 确定性
# --------------------------------------------------------------------------- #
def _fixture_case(inp, turn_count=2):
    mat = inp / "materials"
    mat.mkdir(parents=True, exist_ok=True)
    case = {
        "id": "C00",
        "case_id": "C00",
        "output_contract": {"fields": ["deliverable", "decision", "evidence", "version_limits"]},
        "requests": [
            {"turn_id": "T01", "request": "把 source.txt 忠实译成英文，保留原意。",
             "attachments": ["source.txt"]},
            {"turn_id": "T02", "request": "清理讨论里多余的退让，只改第二段。",
             "attachments": ["draft.txt"]},
        ][:turn_count],
    }
    (inp / "case.json").write_text(json.dumps(case, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    (mat / "source.txt").write_text("本研究未观察到显著差异。", encoding="utf-8")
    (mat / "draft.txt").write_text("第二段：结果可能表明……", encoding="utf-8")
    return case


def selfcheck():
    checks = []

    # 1) 正常夹具：init → 填充决策 → check → merge → complete
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        inp, outp, work = root / "input", root / "output", root / "work"
        _fixture_case(inp)
        r1 = bootstrap_result(str(inp), str(outp), str(work))
        res_path = outp / "result.json"
        checks.append({"id": "bootstrap_valid",
                       "passed": r1.get("case_id") == "C00" and res_path.exists(),
                       "detail": "errors=%s" % r1.get("errors")})
        b1 = res_path.read_bytes()
        r2 = bootstrap_result(str(inp), str(outp), str(work))
        b2 = res_path.read_bytes()
        checks.append({"id": "deterministic_init",
                       "passed": b1 == b2,
                       "detail": "two init runs byte-identical"})

        result, _ = load_json(str(res_path))
        result["result"]["decisions"] = [
            {"turn_id": "T01", "action": ["faithful_translate"],
             "object": {"document": "source.txt", "version": "P02"},
             "scope": "whole_document", "needs_clarification": False,
             "deliverable_ref": "output/T01.md"},
            {"turn_id": "T02", "action": ["clean"],
             "object": {"document": "draft.txt", "version": "v1"},
             "scope": "paragraph", "needs_clarification": False,
             "deliverable_ref": "output/T02.md"},
        ]
        result["evidence"] = [
            {"turn_id": "T01", "claim": "action=faithful_translate",
             "locator": "case.json#requests[0]", "quote": "把 source.txt 忠实译成英文，保留原意。"},
            {"turn_id": "T02", "claim": "scope=paragraph",
             "locator": "case.json#requests[1]", "quote": "只改第二段"},
        ]
        result["deliverables"] = ["T01.md", "T02.md"]
        write_json(res_path, result)
        (outp / "T01.md").write_text("# T01 translation", encoding="utf-8")
        (outp / "T02.md").write_text("# T02 cleaned", encoding="utf-8")

        rep = validate_result(str(res_path), str(work))
        write_json(work / "check_report.json", rep)
        checks.append({"id": "validate_ok",
                       "passed": rep.get("ok") is True,
                       "detail": json.dumps(rep.get("errors"), ensure_ascii=False)})
        merge_reports(str(res_path), str(work))
        final, _ = load_json(str(res_path))
        checks.append({"id": "status_complete",
                       "passed": final.get("status") == "complete",
                       "detail": final.get("status")})

    # 2) 空目录 → insufficient_evidence，不抛异常
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        inp, outp, work = root / "input", root / "output", root / "work"
        inp.mkdir()
        rep = bootstrap_result(str(inp), str(outp), str(work))
        final, _ = load_json(str(outp / "result.json"))
        checks.append({"id": "empty_input",
                       "passed": final.get("status") == "insufficient_evidence",
                       "detail": "status=%s errors=%s" % (final.get("status"), rep.get("errors"))})

    # 3) 坏 JSON → 记录错误、写合法结果、不崩溃
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        inp, outp, work = root / "input", root / "output", root / "work"
        inp.mkdir()
        (inp / "case.json").write_text("{not valid json", encoding="utf-8")
        rep = bootstrap_result(str(inp), str(outp), str(work))
        final, _ = load_json(str(outp / "result.json"))
        checks.append({"id": "bad_json_degrades",
                       "passed": final is not None and "case_json_unreadable" in rep.get("degradations", []),
                       "detail": "status=%s" % rep.get("status")})

    # 4) 缺输入目录 → 返回 input_error 报告，不抛异常
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        inp = root / "no_such_input"
        rep = bootstrap_result(str(inp), str(root / "output"), str(root / "work"))
        checks.append({"id": "missing_input_dir",
                       "passed": "input_dir_missing" in rep.get("errors", []),
                       "detail": "errors=%s" % rep.get("errors")})

    ok = all(c["passed"] for c in checks)
    return {"ok": ok, "checks": checks}
