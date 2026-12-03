#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 边界识别与任务切换 Skill 的共享实现（纯 Python 标准库）。

本模块被 main.py / selftest.py 复用，只负责可自动化的部分：
  - 输入发现与鲁棒解析（空目录、坏 JSON、坏编码、缺参数、超大文件均降级不崩溃）
  - 材料索引（文本段落 / JSON 字符串叶子，均带 locator + 逐字 quote）
  - 版本注册表、逐轮决策记录、一致性校验、结果合并、最小夹具自检

本模块不生成科研内容，不代替模型做"动作/对象/版本/范围"的语义判定；
它只落盘骨架、保存模型逐轮提交的决策与证据、并做确定性复核。

设计取舍（相对参考包）：本包以"每轮决策可溯源 + 全链路不崩溃"为核心，
证据单位从"论文事实 claim"改为"本轮决策 decision"，每条 decision 必须带
locator + 逐字 quote（引用当前请求、历史或附件原文），并显式登记
action/object/version/scope/clarification 五元组。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

# --------------------------------------------------------------------------
# 常量与默认值
# --------------------------------------------------------------------------
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

MAX_FILE_BYTES = 2 * 1024 * 1024        # 单文件解析上限（2MB），超限跳过并登记
MAX_DISCOVER_FILES = 500                # 输入目录最多扫描文件数
MAX_SEGMENT_LEN = 400                   # 索引 quote 的最大字符数
MAX_JSON_LEAVES = 2000                  # 单个 JSON 展平字符串叶子上限
MAX_INDEX_TEXT_LEN = 20000              # 文本材料在索引中保留的全文长度上限

DEFAULT_CONTRACT = ["deliverable", "decision_trace", "version_limits"]
CONTRACT_DEFAULTS = {
    "deliverable": [],
    "decision_trace": [],
    "version_limits": {},
    "fact_source_map": [],
    "sources": [],
    "uncertainty": [],
    "pending_human": [],
    "change_log": [],
}
FIXED_FIELDS = [
    "status", "sources", "uncertainty", "pending_human", "change_log",
    "errors", "degradations", "runtime",
]
STATUS_OK = ["complete", "partial", "insufficient_evidence", "input_error", "failed"]

CASE_BASENAMES = ("case.json", "input.json")
TASK_BASENAMES = ("task.md", "task.txt", "task-instruction.txt", "output-requirements.md")
TEXT_EXTS = (".txt", ".md", ".markdown")
JSON_EXTS = (".json",)


# --------------------------------------------------------------------------
# 鲁棒读取：任何路径都不应让进程崩溃
# --------------------------------------------------------------------------
def safe_read_text(path, limit=MAX_FILE_BYTES):
    """返回 (text, size, encoding, errors)。永不抛异常。"""
    errs = []
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", 0, None, ["stat_error:%s" % exc]
    if size > limit:
        return "", size, None, ["oversized:%d>%d" % (size, limit)]
    if size == 0:
        return "", 0, "empty", errs
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return "", size, None, ["read_error:%s" % exc]
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc), size, enc, errs
        except (UnicodeDecodeError, LookupError):
            errs.append("decode_fail:%s" % enc)
    # latin-1 对任意字节流都能解码，作为最终兜底
    text = raw.decode("latin-1", errors="replace")
    errs.append("decode_fallback:latin-1")
    return text, size, "latin-1", errs


def _salvage_json(text):
    """坏 JSON 的轻量抢救：截取首 '{' 到末 '}' 或首 '[' 到末 ']'。"""
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        s = text.find(open_ch)
        e = text.rfind(close_ch)
        if s != -1 and e > s:
            try:
                return json.loads(text[s:e + 1])
            except (ValueError, TypeError):
                continue
    return None


def safe_read_json(path, limit=MAX_FILE_BYTES):
    """返回 (obj_or_None, errors)。坏 JSON / 坏编码 / 超大文件均降级。"""
    text, size, enc, errs = safe_read_text(path, limit)
    if errs and any("oversized" in e for e in errs):
        return None, errs
    if text.strip() == "":
        return None, errs + ["empty_file"]
    try:
        return json.loads(text), errs
    except (ValueError, json.JSONDecodeError) as exc:  # json.JSONDecodeError 是 ValueError 子类
        errs.append("json_error:%s" % exc)
    obj = _salvage_json(text)
    if obj is not None:
        errs.append("json_salvaged")
        return obj, errs
    errs.append("json_unparseable")
    return None, errs


def _write_json(path, obj):
    """原子写 JSON：先写临时文件再 replace；返回错误字符串或 None。"""
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, path)
        return None
    except OSError as exc:
        return "write_error:%s" % exc


def _write_text(path, text):
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return None
    except OSError as exc:
        return "write_error:%s" % exc


def _log(step, note, extra=None):
    entry = {"ts": "step-%s" % step, "step": step, "note": note}
    if isinstance(extra, dict):
        entry.update(extra)
    return entry


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描输入目录，分类文件。返回确定性字典（列表均已排序）。"""
    result = {
        "dir": input_dir,
        "case_path": None,
        "task_paths": [],
        "text_materials": [],
        "json_materials": [],
        "requests_paths": [],
        "evidence_paths": [],
        "other": [],
        "errors": [],
        "skipped": [],
    }
    if not os.path.isdir(input_dir):
        result["errors"].append("input_dir_missing:%s" % input_dir)
        return result

    files = []
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        names.sort()
        for name in names:
            path = os.path.join(root, name)
            try:
                rel = os.path.relpath(path, input_dir).replace("\\", "/")
            except ValueError:
                rel = name
            files.append((path, rel))
            if len(files) >= MAX_DISCOVER_FILES:
                result["skipped"].append(
                    {"reason": "discover_limit", "limit": MAX_DISCOVER_FILES}
                )
                break
        if len(files) >= MAX_DISCOVER_FILES:
            break

    for path, rel in files:
        base = os.path.basename(path).lower()
        if base in CASE_BASENAMES and result["case_path"] is None:
            result["case_path"] = path
            continue
        if base in TASK_BASENAMES:
            result["task_paths"].append(path)
            continue
        if base == "requests.json":
            result["requests_paths"].append(path)
            continue
        if base == "evidence.json":
            result["evidence_paths"].append(path)
            continue
        ext = os.path.splitext(base)[1].lower()
        if ext in TEXT_EXTS:
            result["text_materials"].append(path)
        elif ext in JSON_EXTS:
            result["json_materials"].append(path)
        else:
            result["other"].append(path)

    for key in ("task_paths", "text_materials", "json_materials",
                "requests_paths", "evidence_paths", "other", "errors", "skipped"):
        result[key] = sorted(result[key])
    return result


# --------------------------------------------------------------------------
# 材料索引
# --------------------------------------------------------------------------
def _split_paragraphs(text):
    """按空行切段，去掉首尾空白；保留可定位的段落序。"""
    parts = re.split(r"\n\s*\n", text)
    segs = []
    for idx, part in enumerate(parts, 1):
        stripped = part.strip()
        if not stripped:
            continue
        segs.append((idx, stripped))
    return segs


def flatten_json(obj, prefix="", out=None, counter=None,
                 limit=MAX_JSON_LEAVES, maxlen=MAX_SEGMENT_LEN):
    """把 JSON 中的字符串叶子展平为 locator + 逐字 quote。"""
    if out is None:
        out = []
    if counter is None:
        counter = {"n": 0}
    if isinstance(obj, str):
        if counter["n"] < limit:
            counter["n"] += 1
            quote = obj if len(obj) <= maxlen else obj[:maxlen] + "…[截断]"
            out.append({"locator": prefix or "$", "quote": quote})
        return out
    if isinstance(obj, dict):
        for key in sorted(obj.keys()):
            new_prefix = "%s.%s" % (prefix, key) if prefix else str(key)
            flatten_json(obj[key], new_prefix, out, counter, limit, maxlen)
    elif isinstance(obj, list):
        for i, item in enumerate(obj[:1000]):
            new_prefix = "%s[%d]" % (prefix, i)
            flatten_json(item, new_prefix, out, counter, limit, maxlen)
    return out


def _json_summary(obj):
    if isinstance(obj, dict):
        return {
            "type": "object",
            "keys": sorted(obj.keys())[:200],
            "key_count": len(obj),
        }
    if isinstance(obj, list):
        return {"type": "array", "length": len(obj)}
    if isinstance(obj, str):
        return {"type": "string", "length": len(obj)}
    return {"type": type(obj).__name__}


def build_material_index(input_dir, work_dir):
    """扫描并索引全部材料；返回 report（含写到 work_dir 的路径）。"""
    report = {"discover": discover_inputs(input_dir), "materials": [],
              "errors": [], "degradations": []}
    disc = report["discover"]
    report["errors"].extend(disc["errors"])

    index = {"materials": [], "errors": [], "degradations": []}

    def _add(path, kind):
        size = 0
        try:
            size = os.path.getsize(path)
        except OSError as exc:
            index["errors"].append({"path": path, "error": "stat_error:%s" % exc})
            return
        if size > MAX_FILE_BYTES:
            index["degradations"].append({
                "path": path, "reason": "oversized", "bytes": size,
                "limit": MAX_FILE_BYTES,
            })
            return

        entry = {
            "path": path,
            "rel": os.path.relpath(path, input_dir).replace("\\", "/"),
            "bytes": size,
            "kind": kind,
            "sha256": _sha256(path),
            "segments": [],
            "errors": [],
        }

        if kind == "text":
            text, _sz, enc, errs = safe_read_text(path)
            entry["encoding"] = enc
            entry["errors"].extend(errs)
            for idx, seg in _split_paragraphs(text):
                entry["segments"].append({
                    "locator": "%s#p%d" % (entry["rel"], idx),
                    "quote": seg if len(seg) <= MAX_SEGMENT_LEN else seg[:MAX_SEGMENT_LEN] + "…[截断]",
                })
            entry["text_preview"] = text[:MAX_INDEX_TEXT_LEN]
        else:
            obj, errs = safe_read_json(path)
            entry["errors"].extend(errs)
            if obj is None:
                entry["parseable"] = False
            else:
                entry["parseable"] = True
                entry["summary"] = _json_summary(obj)
                leaves = flatten_json(obj, entry["rel"])
                entry["segments"] = leaves
                entry["truncated_leaves"] = len(leaves) >= MAX_JSON_LEAVES
        index["materials"].append(entry)

    if disc["case_path"]:
        _add(disc["case_path"], "json")
    for p in disc["task_paths"]:
        _add(p, "text")
    for p in disc["text_materials"]:
        _add(p, "text")
    for p in disc["json_materials"]:
        _add(p, "json")
    for p in disc["requests_paths"]:
        _add(p, "json")
    for p in disc["evidence_paths"]:
        _add(p, "json")

    index["case_path"] = disc["case_path"]
    index["task_paths"] = disc["task_paths"]
    index["requests_paths"] = disc["requests_paths"]
    index["evidence_paths"] = disc["evidence_paths"]
    index["expected_turns"] = _count_requests(disc["requests_paths"])
    index["seeded_versions"] = _seed_versions(index["materials"])

    out_path = os.path.join(work_dir, "material_index.json")
    err = _write_json(out_path, index)
    if err:
        report["errors"].append(err)
    report["index_path"] = out_path
    report["material_count"] = len(index["materials"])
    report["degradations"].extend(index["degradations"])
    report["errors"].extend(index["errors"])
    return report


def _sha256(path, chunk=1024 * 1024):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            while True:
                block = fh.read(chunk)
                if not block:
                    break
                h.update(block)
        return h.hexdigest()
    except OSError:
        return "unreadable"


def _count_requests(requests_paths):
    """从 requests.json 推断期望轮数；无法确定返回 None。"""
    for path in requests_paths:
        obj, errs = safe_read_json(path)
        if obj is None:
            continue
        if isinstance(obj, list):
            return len(obj)
        if isinstance(obj, dict):
            for key in ("requests", "turns", "items", "rounds", "messages"):
                val = obj.get(key)
                if isinstance(val, list):
                    return len(val)
            t_keys = [k for k in obj.keys() if re.match(r"^T\d+$", k, re.I)]
            if t_keys:
                return len(t_keys)
    return None


def _seed_versions(materials):
    """从文件名做轻量版本种子；真正的版本归属由模型 record 修正。"""
    reg = {}
    for m in materials:
        rel = m.get("rel", "")
        stem = re.sub(r"\.(txt|json|md|markdown)$", "", os.path.basename(rel))
        if not stem:
            continue
        ver = "v0"
        mch = re.search(r"v(\d+)", stem, re.I)
        if mch:
            ver = "v%s" % mch.group(1)
        reg.setdefault(stem, []).append({
            "version": ver,
            "source_file": rel,
            "source": "filename_seed",
        })
    return reg


# --------------------------------------------------------------------------
# 骨架与元数据
# --------------------------------------------------------------------------
def resolve_case_id(input_dir, case_obj, discover):
    if isinstance(case_obj, dict):
        for key in ("id", "case_id", "challenge_id"):
            val = case_obj.get(key)
            if isinstance(val, str) and val:
                return val
            if isinstance(val, int):
                return str(val)
    if discover.get("case_path"):
        base = os.path.basename(discover["case_path"])
        return os.path.splitext(base)[0]
    if input_dir and os.path.isdir(input_dir):
        return os.path.basename(os.path.abspath(input_dir)) or "unknown"
    return "unknown"


def resolve_output_contract(case_obj):
    if isinstance(case_obj, dict):
        oc = case_obj.get("output_contract")
        if isinstance(oc, list):
            fields = [str(x) for x in oc]
        elif isinstance(oc, dict):
            fields = [str(k) for k in oc.keys()]
        elif isinstance(oc, str) and oc:
            fields = [oc]
        else:
            fields = []
        if fields:
            return fields
    return list(DEFAULT_CONTRACT)


def _new_result(case_id, contract_fields, status):
    result = {"case_id": case_id}
    for field in contract_fields:
        result[field] = CONTRACT_DEFAULTS.get(field, None)
    for field in FIXED_FIELDS:
        result[field] = CONTRACT_DEFAULTS.get(field, []) if field in CONTRACT_DEFAULTS else []
    result["status"] = status
    result["runtime"] = {"seconds_budget": 900, "requests_budget": 64}
    result["change_log"] = []
    result["errors"] = []
    result["degradations"] = []
    return result


def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：前 3 分钟内落盘 result.json 骨架 + 材料索引 + 会话状态。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    discover = discover_inputs(input_dir)
    case_obj = None
    case_errs = []
    if discover["case_path"]:
        case_obj, case_errs = safe_read_json(discover["case_path"])
        if case_obj is not None and not isinstance(case_obj, dict):
            # 抢救出的内容不是对象（如坏 JSON 只抢救出数组），按输入错误处理
            case_errs.append("case_not_object:parsed_type=%s" % type(case_obj).__name__)
            case_obj = None

    case_id = resolve_case_id(input_dir, case_obj, discover)
    contract_fields = resolve_output_contract(case_obj)

    # 状态诚实：缺输入 / 坏输入 / 正常待完成
    if discover["case_path"] is None and discover["task_paths"] == [] \
            and discover["text_materials"] == [] and discover["json_materials"] == []:
        status = "insufficient_evidence"
    elif discover["case_path"] is not None and case_obj is None:
        status = "input_error"
    else:
        status = "partial"

    result = _new_result(case_id, contract_fields, status)
    if case_errs:
        result["errors"].extend(
            {"path": discover["case_path"], "error": e} for e in case_errs
        )

    # 空会话状态：逐轮决策从这里开始追加
    session = {
        "case_id": case_id,
        "turns": [],
        "expected_turns": None,
        "version_registry": {},
    }
    session_path = os.path.join(work_dir, "session_state.json")
    _write_json(session_path, session)

    version_path = os.path.join(work_dir, "version_registry.json")
    _write_json(version_path, {})

    # 材料索引
    index_report = build_material_index(input_dir, work_dir)
    if index_report.get("index_path"):
        result["degradations"].extend(index_report["degradations"])
        result["errors"].extend(index_report["errors"])
    if discover.get("requests_paths"):
        session["expected_turns"] = _count_requests(discover["requests_paths"])
        _write_json(session_path, session)

    contract_meta = {
        "case_id": case_id,
        "output_contract": contract_fields,
        "status": status,
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
    }
    contract_path = os.path.join(work_dir, "contract_meta.json")
    _write_json(contract_path, contract_meta)

    result["change_log"].append(
        _log("init", "落盘 result.json 骨架与材料索引；deliverable 尚未产出", {"status": status})
    )

    result_path = os.path.join(output_dir, "result.json")
    write_err = _write_json(result_path, result)
    if write_err:
        result["errors"].append(write_err)

    return {
        "case_id": case_id,
        "status": status,
        "output_contract": contract_fields,
        "result_path": result_path,
        "index_path": index_report.get("index_path"),
        "session_path": session_path,
        "version_path": version_path,
        "material_count": index_report.get("material_count", 0),
        "errors": result["errors"],
        "degradations": result["degradations"],
    }


# --------------------------------------------------------------------------
# 决策记录（模型逐轮提交）
# --------------------------------------------------------------------------
def _load_json(path, default):
    if not os.path.isfile(path):
        return default
    obj, _errs = safe_read_json(path)
    return obj if obj is not None else default


def record_decision(work_dir, decision, decision_file=None):
    """把一轮决策追加到 session_state.json，并更新版本注册表。

    decision 必须是 dict，至少含 turn 与 action；object/version/scope/clarification
    可为空但建议显式给出。evidence 每条须含 locator + quote。
    """
    session_path = os.path.join(work_dir, "session_state.json")
    session = _load_json(session_path, {"case_id": "unknown", "turns": []})
    if not isinstance(session, dict):
        session = {"case_id": "unknown", "turns": []}
    session.setdefault("turns", [])

    if decision is None and decision_file:
        decision, _errs = safe_read_json(decision_file)
    if isinstance(decision, (str, bytes)):
        try:
            decision = json.loads(decision)
        except (ValueError, TypeError):
            decision = None
    if not isinstance(decision, dict):
        return {"ok": False, "error": "decision_must_be_json_object", "session_path": session_path}

    turn = decision.get("turn")
    if turn is None or not isinstance(turn, (int, float, str)):
        return {"ok": False, "error": "decision_requires_turn", "session_path": session_path}

    norm = {
        "turn": turn,
        "request_id": decision.get("request_id"),
        "action": decision.get("action", []),
        "object": decision.get("object"),
        "version": decision.get("version"),
        "scope": decision.get("scope"),
        "clarification": decision.get("clarification"),
        "evidence": decision.get("evidence", []),
        "response_path": decision.get("response_path"),
        "response_quote": decision.get("response_quote"),
        "note": decision.get("note"),
    }
    if not isinstance(norm["action"], list):
        norm["action"] = [norm["action"]] if norm["action"] is not None else []
    if not isinstance(norm["evidence"], list):
        norm["evidence"] = []

    # 替换同轮已有记录（幂等），保证重复运行一致
    session["turns"] = [t for t in session["turns"] if t.get("turn") != turn]
    session["turns"].append(norm)
    session["turns"].sort(key=lambda t: _turn_key(t.get("turn")))

    # 版本注册表：object+version 登记来源文件
    reg_path = os.path.join(work_dir, "version_registry.json")
    reg = _load_json(reg_path, {})
    if not isinstance(reg, dict):
        reg = {}
    obj_name = norm["object"]
    if obj_name:
        reg.setdefault(str(obj_name), [])
        seen = any(
            e.get("version") == norm["version"] for e in reg[str(obj_name)]
        )
        if not seen and norm["version"]:
            source_file = decision.get("source_file")
            if not source_file and norm.get("evidence"):
                source_file = norm["evidence"][0].get("locator", "").split("#")[0]
            reg[str(obj_name)].append({
                "version": norm["version"],
                "source_file": source_file,
                "first_turn": turn,
            })
    _write_json(reg_path, reg)

    err = _write_json(session_path, session)
    if err:
        return {"ok": False, "error": err, "session_path": session_path}
    return {
        "ok": True,
        "session_path": session_path,
        "version_path": reg_path,
        "turns_recorded": len(session["turns"]),
        "decision": norm,
    }


def _turn_key(turn):
    if isinstance(turn, (int, float)):
        return (0, float(turn), "")
    s = str(turn)
    m = re.match(r"^(\D*)(\d+)$", s)
    if m:
        return (1, int(m.group(2)), m.group(1))
    return (2, 0, s)


# --------------------------------------------------------------------------
# 一致性校验
# --------------------------------------------------------------------------
def check_consistency(work_dir, result_path=None):
    session_path = os.path.join(work_dir, "session_state.json")
    index_path = os.path.join(work_dir, "material_index.json")
    session = _load_json(session_path, {"turns": []})
    index = _load_json(index_path, {"materials": []})

    report = {
        "ok": True,
        "session_path": session_path,
        "result_path": result_path,
        "checks": {},
        "issues": [],
    }

    turns = session.get("turns", []) if isinstance(session, dict) else []
    expected = session.get("expected_turns") if isinstance(session, dict) else None

    # 已知 locator 前缀集合：材料文件 + requests 文件
    known_files = set()
    for m in index.get("materials", []):
        known_files.add(m.get("rel"))
    for req in index.get("requests_paths", []):
        known_files.add(os.path.basename(req))
    for disc_file in (index.get("case_path"),):
        if disc_file:
            known_files.add(os.path.basename(disc_file))
    # 直接允许任意 locator（模型可用请求原文），只检查格式是否含 '#' 或文件名
    dangling = []
    missing_fields = []
    clarification_ok = True

    for t in turns:
        tid = t.get("turn", "?")
        if not t.get("action"):
            missing_fields.append("turn %s: action 为空" % tid)
        ev = t.get("evidence", [])
        if not ev:
            missing_fields.append("turn %s: evidence 为空（需 locator + 逐字 quote）" % tid)
        for e in ev:
            loc = e.get("locator", "")
            quote = e.get("quote", "")
            if not loc or not isinstance(quote, str) or quote == "":
                missing_fields.append("turn %s: evidence 缺 locator 或 quote" % tid)
            if loc and "#" not in loc and "/" not in loc:
                dangling.append("turn %s: locator 无定位符「%s」" % (tid, loc))
        if t.get("clarification"):
            if not isinstance(t["clarification"], str) or not t["clarification"].strip():
                clarification_ok = False
                report["issues"].append("turn %s: clarification 应为非空问题文本" % tid)

    report["checks"]["missing_fields"] = missing_fields
    report["checks"]["dangling_locator"] = dangling
    report["checks"]["expected_turns"] = expected
    report["checks"]["recorded_turns"] = len(turns)
    report["checks"]["clarification"] = clarification_ok

    if expected is not None and len(turns) < expected:
        report["issues"].append(
            "轮数不完整：期望 %s，已记录 %s" % (expected, len(turns))
        )
    if missing_fields or dangling or not clarification_ok:
        report["issues"].extend(missing_fields)
        report["issues"].extend(dangling)
        report["ok"] = False

    # result.json 可读性校验
    if result_path:
        if not os.path.isfile(result_path):
            report["ok"] = False
            report["issues"].append("result.json 不存在")
        else:
            obj, errs = safe_read_json(result_path)
            if obj is None:
                report["ok"] = False
                report["issues"].append("result.json 不可解析: %s" % "; ".join(errs))
            else:
                for key in ("case_id", "status"):
                    if key not in obj:
                        report["ok"] = False
                        report["issues"].append("result.json 缺 %s" % key)

    check_path = os.path.join(work_dir, "check_report.json")
    _write_json(check_path, report)
    report["check_path"] = check_path
    return report


# --------------------------------------------------------------------------
# 结果合并
# --------------------------------------------------------------------------
def merge_reports(result_path, work_dir):
    session_path = os.path.join(work_dir, "session_state.json")
    index_path = os.path.join(work_dir, "material_index.json")
    check_path = os.path.join(work_dir, "check_report.json")
    reg_path = os.path.join(work_dir, "version_registry.json")

    session = _load_json(session_path, {"turns": []})
    index = _load_json(index_path, {"materials": []})
    check = _load_json(check_path, {})
    reg = _load_json(reg_path, {})

    result = _load_json(result_path, None)
    if not isinstance(result, dict):
        result = _new_result(
            session.get("case_id", "unknown"), list(DEFAULT_CONTRACT), "failed"
        )

    turns = session.get("turns", []) if isinstance(session, dict) else []
    turns = sorted(turns, key=lambda t: _turn_key(t.get("turn")))

    # 回填主产物字段（保持原契约键，未知键不删）
    for key, default in CONTRACT_DEFAULTS.items():
        if key in result and result[key] is None:
            result[key] = default

    deliverable = []
    decision_trace = []
    for t in turns:
        deliverable.append({
            "turn": t.get("turn"),
            "request_id": t.get("request_id"),
            "action": t.get("action", []),
            "clarification": t.get("clarification"),
            "response_path": t.get("response_path"),
            "response_quote": t.get("response_quote"),
        })
        decision_trace.append({
            "turn": t.get("turn"),
            "action": t.get("action", []),
            "object": t.get("object"),
            "version": t.get("version"),
            "scope": t.get("scope"),
            "clarification": t.get("clarification"),
            "evidence": t.get("evidence", []),
        })
    if "deliverable" in result:
        result["deliverable"] = deliverable
    if "decision_trace" in result:
        result["decision_trace"] = decision_trace
    if "version_limits" in result:
        result["version_limits"] = reg if isinstance(reg, dict) else {}

    # sources：材料条目 + 决策证据
    sources = []
    for m in index.get("materials", []):
        sources.append({
            "rel": m.get("rel"),
            "bytes": m.get("bytes"),
            "sha256": m.get("sha256"),
            "kind": m.get("kind"),
            "parseable": m.get("parseable", m.get("kind") == "text"),
        })
    for t in turns:
        for e in t.get("evidence", []):
            sources.append({
                "kind": "decision_evidence",
                "turn": t.get("turn"),
                "locator": e.get("locator"),
                "quote": e.get("quote"),
            })
    result["sources"] = sources

    # change_log：补齐 record/merge 两步
    recorded = {lg.get("ts") for lg in result.get("change_log", []) if isinstance(lg, dict)}
    if "step-record" not in recorded and turns:
        result.setdefault("change_log", []).append(
            _log("record", "已记录 %d 轮决策" % len(turns))
        )
    if "step-check" not in recorded:
        result.setdefault("change_log", []).append(
            _log("check", "一致性校验完成", {"ok": check.get("ok")})
        )
    if "step-merge" not in recorded:
        result.setdefault("change_log", []).append(
            _log("merge", "合并决策与证据到 result.json")
        )

    # 状态提升：仅在无悬空、无缺项、轮数齐、有交付时置 complete
    issues = check.get("issues", []) if isinstance(check, dict) else []
    expected = session.get("expected_turns") if isinstance(session, dict) else None
    turns_ok = (expected is None) or (len(turns) >= expected)
    complete = (
        bool(turns)
        and turns_ok
        and check.get("ok", False)
        and not issues
        and any(t.get("response_path") or t.get("response_quote") for t in turns)
    )
    if complete:
        result["status"] = "complete"
    elif turns:
        result["status"] = "partial"
    # 否则保留 init 阶段已定的 insufficient_evidence / input_error

    # uncertainty / pending_human：合并 check 问题与显式澄清
    if "uncertainty" in result and not isinstance(result.get("uncertainty"), list):
        result["uncertainty"] = []
    if "pending_human" in result and not isinstance(result.get("pending_human"), list):
        result["pending_human"] = []
    for issue in issues:
        result.setdefault("uncertainty", []).append({"note": issue, "source": "check"})
    for t in turns:
        if t.get("clarification"):
            result.setdefault("pending_human", []).append({
                "turn": t.get("turn"),
                "question": t.get("clarification"),
            })

    err = _write_json(result_path, result)
    if err:
        result.setdefault("errors", []).append(err)
    return {
        "status": result.get("status"),
        "result_path": result_path,
        "turns": len(turns),
        "issues": issues,
        "errors": result.get("errors", []),
    }


# --------------------------------------------------------------------------
# 最小夹具自检
# --------------------------------------------------------------------------
def selfcheck():
    import tempfile

    root = tempfile.mkdtemp(prefix="writing07_selftest_")
    report = {"ok": True, "cases": []}

    def run_case(name, input_dir, expect_status):
        out = os.path.join(root, name, "output")
        work = os.path.join(root, name, "work")
        try:
            boot = bootstrap_result(input_dir, out, work)
            result = _load_json(os.path.join(out, "result.json"), None)
            case_ok = bool(result) and result.get("status") == expect_status
            report["cases"].append({
                "name": name, "ok": case_ok,
                "status": result.get("status") if result else None,
                "expect": expect_status,
            })
            return case_ok
        except Exception as exc:  # noqa: BLE001 —— 自检必须兜住一切
            report["cases"].append({"name": name, "ok": False, "error": str(exc)})
            return False

    # 1) 空输入目录
    empty = os.path.join(root, "empty")
    os.makedirs(empty)
    ok_empty = run_case("empty_input", empty, "insufficient_evidence")

    # 2) 坏 JSON case.json
    bad = os.path.join(root, "badjson")
    os.makedirs(bad)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as fh:
        fh.write('{"id": "c-bad", "output_contract": ["deliverable"], "broken": ')
    ok_bad = run_case("bad_json", bad, "input_error")

    # 3) 正常最小案例：case + task + 材料 + requests
    good = os.path.join(root, "good")
    os.makedirs(os.path.join(good, "materials"))
    with open(os.path.join(good, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({"id": "c-good", "output_contract": ["deliverable", "decision_trace"]}, fh)
    with open(os.path.join(good, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# task\n\n请识别本轮动作。")
    with open(os.path.join(good, "materials", "requests.json"), "w", encoding="utf-8") as fh:
        json.dump({"requests": [{"id": "T01", "text": "把原稿译成英文"}]}, fh)
    with open(os.path.join(good, "materials", "source.txt"), "w", encoding="utf-8") as fh:
        fh.write("第一段。\n\n第二段。")
    ok_good = run_case("good_case", good, "partial")

    # 4) 决策记录 + 合并全流程（在 good_case 目录上继续）
    ok_flow = True
    try:
        out = os.path.join(root, "good_case", "output")
        work = os.path.join(root, "good_case", "work")
        rec = record_decision(work, {
            "turn": 1, "request_id": "T01",
            "action": ["translate_faithful"], "object": "source.txt", "version": "v0",
            "scope": "whole", "clarification": None,
            "evidence": [{"locator": "requests.json#T01", "quote": "把原稿译成英文"}],
            "response_path": os.path.join(out, "turn_01.md"),
        })
        with open(os.path.join(out, "turn_01.md"), "w", encoding="utf-8") as fh:
            fh.write("This is the faithful translation.")
        chk = check_consistency(work, result_path=os.path.join(out, "result.json"))
        merged = merge_reports(os.path.join(out, "result.json"), work)
        final = _load_json(os.path.join(out, "result.json"), None)
        ok_flow = bool(rec.get("ok")) and bool(final) and final.get("status") == "complete"
        report["cases"].append({
            "name": "full_flow", "ok": ok_flow,
            "status": final.get("status") if final else None,
            "check_ok": chk.get("ok"),
        })
    except Exception as exc:  # noqa: BLE001
        report["cases"].append({"name": "full_flow", "ok": False, "error": str(exc)})
        ok_flow = False

    # 5) 确定性：重复 record 同轮幂等
    try:
        work = os.path.join(root, "good_case", "work")
        before = _load_json(os.path.join(work, "session_state.json"), {"turns": []})
        record_decision(work, {
            "turn": 1, "request_id": "T01", "action": ["translate_faithful"],
            "object": "source.txt", "version": "v0", "scope": "whole",
            "evidence": [{"locator": "requests.json#T01", "quote": "把原稿译成英文"}],
        })
        after = _load_json(os.path.join(work, "session_state.json"), {"turns": []})
        ok_idem = len(before.get("turns", [])) == len(after.get("turns", []))
        report["cases"].append({"name": "idempotent_record", "ok": ok_idem})
    except Exception as exc:  # noqa: BLE001
        report["cases"].append({"name": "idempotent_record", "ok": False, "error": str(exc)})
        ok_idem = False

    ok_all = all([
        ok_empty, ok_bad, ok_good, ok_flow, ok_idem,
    ])
    report["ok"] = ok_all
    return report


if __name__ == "__main__":
    rep = selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep.get("ok") else 1)
