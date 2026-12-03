#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（纯标准库）。

本模块不生成科研内容，只负责机械性工作：
  * 读取输入、落盘 result.json 骨架 + 材料索引 + 七个产物骨架（早落盘）
  * 校验术语 / 证据 / 来源三者之间的引用完整性
  * 检查输出契约完整性与一致性
  * 合并 evidence / check 报告回 result.json
  * 最小夹具自检（空输入、坏 JSON、正常全流程）

术语内容（中文、英文、定义、使用边界、别名）由调用本 Skill 的 Agent 依据
离线材料填写；本模块只保证"填出来的东西可回查、可复核、失败可解释"。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys
import tempfile

# ---------------------------------------------------------------------------
# 契约常量
# ---------------------------------------------------------------------------

DEFAULT_CONTRACT_PATHS = {
    "terms": "terms.json",
    "pending": "pending.json",
    "sources": "sources.json",
    "evidence": "evidence.json",
    "changes": "changes.json",
    "run_log": "run-log.json",
    "summary": "summary.md",
}

# result.json 的"题目 output_contract 字段"（示例结构来自 task.md）
DEFAULT_CONTRACT_FIELDS = list(DEFAULT_CONTRACT_PATHS.keys())

STATUS_VALUES = {
    "complete", "partial", "insufficient_evidence", "input_error", "failed",
}

SOURCE_STATUS = {"read", "unread", "missing", "access_failed", "concept_mismatch"}
TERM_STATUS = {"collected", "pending", "merged", "rejected"}
PENDING_REASONS = {
    "missing", "unread", "access_failed", "concept_mismatch",
    "insufficient_evidence", "conflict", "unverified",
}

PLACEHOLDER_QUOTES = {"", "[无法解析]", "[缺失]", "无法解析", "missing"}


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# 文件 I/O（容错）
# ---------------------------------------------------------------------------

def read_bytes(path: str):
    try:
        with open(path, "rb") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, str(exc)


def read_text_safe(path: str):
    """按 utf-8-sig / utf-8 / gb18030 / latin-1 顺序容错读取文本。"""
    data, err = read_bytes(path)
    if err:
        return None, err
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1", errors="replace"), None


def read_json_safe(path: str):
    text, err = read_text_safe(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, TypeError) as exc:
        return None, "bad json: %s" % exc


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: str, obj, indent: int = 2) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent)
        fh.write("\n")
    return path


def write_text(path: str, text: str) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------

_CASE_NAMES = ("case.json", "case.yaml", "case.yml", "input.json")
_SKIP_DIRS = {"__pycache__", ".git"}


def list_files(root: str):
    """递归列出 root 下所有普通文件，返回绝对路径列表（跳过缓存目录）。"""
    out = []
    if not os.path.isdir(root):
        return out
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in files:
            out.append(os.path.join(base, name))
    return sorted(out)


def rel_display(path: str, base: str) -> str:
    try:
        return os.path.relpath(path, base)
    except ValueError:
        return path


def scan_inputs(input_dir: str):
    """扫描输入目录：识别 case 文件与材料文件，记录大小、哈希、读取状态。"""
    inputs = []
    case_path = None
    case_err = None
    files = list_files(input_dir)
    for abs_path in files:
        rel = rel_display(abs_path, input_dir).replace("\\", "/")
        data, err = read_bytes(abs_path)
        if err:
            inputs.append({
                "path": rel, "type": os.path.splitext(abs_path)[1].lstrip(".") or "unknown",
                "size": 0, "sha256": None, "status": "access_failed", "error": err,
            })
            continue
        ext = os.path.splitext(abs_path)[1].lstrip(".").lower() or "unknown"
        entry = {
            "path": rel, "type": ext, "size": len(data),
            "sha256": sha256_hex(data), "status": "unread",
        }
        if os.path.basename(abs_path).lower() in _CASE_NAMES and case_path is None:
            entry["role"] = "case"
            case_path = abs_path
        inputs.append(entry)

    if case_path is None:
        return inputs, None, "NO_CASE", None

    obj, err = read_json_safe(case_path)
    if err:
        # 尝试极简 YAML：仅抽取顶层 id / case_id 标量，其余降级
        text, _ = read_text_safe(case_path)
        obj = _minimal_yaml(text)
        if obj is not None:
            obj["_yaml_partial"] = True
            return inputs, obj, None, None
        return inputs, None, err, None
    return inputs, obj, None, case_path


def _minimal_yaml(text: str):
    """极简 YAML 标量抽取（不依赖 PyYAML），仅供坏环境下降级定位 case_id。"""
    if not text:
        return None
    out = {}
    try:
        for line in text.splitlines():
            line = line.rstrip("\n")
            if ":" not in line or line.lstrip().startswith(("#", "-")):
                continue
            key, _, val = line.partition(":")
            key = key.strip().strip("\"'")
            val = val.strip().strip("\"'")
            if key in ("id", "case_id", "challenge_id") and val:
                out[key] = val
    except Exception:
        return None
    return out or None


def infer_case_id(case_obj, input_dir: str) -> str:
    if isinstance(case_obj, dict):
        for key in ("case_id", "id", "challenge_id"):
            val = case_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return "case"


def extract_output_contract(case_obj):
    """从 case.json 抽取 output_contract；缺省回退到题目示范的七个产物。

    返回 (fields, paths)：fields 为 result.json 顶层键，paths 为默认产物文件名。
    支持 dict 值（字段名 -> 文件名）与 list 值两种写法。
    """
    if not isinstance(case_obj, dict):
        return list(DEFAULT_CONTRACT_FIELDS), dict(DEFAULT_CONTRACT_PATHS)
    raw = case_obj.get("output_contract")
    fields = []
    paths = dict(DEFAULT_CONTRACT_PATHS)
    if isinstance(raw, dict):
        for key, val in raw.items():
            if isinstance(key, str) and key.strip():
                fields.append(key.strip())
                if isinstance(val, str) and val.strip():
                    paths[key.strip()] = val.strip()
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                fields.append(item.strip())
            elif isinstance(item, dict) and isinstance(item.get("field"), str):
                f = item["field"].strip()
                fields.append(f)
                if isinstance(item.get("path"), str) and item["path"].strip():
                    paths[f] = item["path"].strip()
    if not fields:
        fields = list(DEFAULT_CONTRACT_FIELDS)
    return fields, paths


def contract_paths(fields, paths):
    """字段名 -> 产物文件名的默认映射。"""
    out = {}
    for f in fields:
        if f in paths:
            out[f] = paths[f]
        elif f == "summary":
            out[f] = "summary.md"
        elif f == "run_log":
            out[f] = "run-log.json"
        else:
            out[f] = f + ".json"
    return out


# ---------------------------------------------------------------------------
# Step 0：早落盘（result.json 骨架 + 材料索引 + 产物骨架）
# ---------------------------------------------------------------------------

def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    """前 3 分钟必做：写合法 partial 骨架，保证任何中断都留下可读产物。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    inputs, case_obj, case_err, case_path = scan_inputs(input_dir)
    case_id = infer_case_id(case_obj, input_dir)
    fields, paths = extract_output_contract(case_obj)
    cpaths = contract_paths(fields, paths)

    has_material = any(
        it.get("role") != "case" and it.get("status") != "access_failed" for it in inputs
    )
    if case_err == "NO_CASE":
        # 无 case 文件：无材料 -> 材料不足；有材料缺任务描述 -> 输入错误
        status = "insufficient_evidence" if not has_material else "input_error"
    elif case_err:
        status = "input_error"
    elif not has_material:
        status = "insufficient_evidence"
    else:
        status = "partial"

    ts = now_iso()
    result = {
        "case_id": case_id,
        "status": status,
    }
    # output_contract 全部字段：值为产物相对路径（骨架阶段先落盘路径）
    for f in fields:
        result[f] = cpaths.get(f, f + ".json")
    result.update({
        "source_map": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{
            "ts": ts, "step": "init", "action": "bootstrap",
            "note": "落盘 result.json 骨架与七个产物骨架（status=%s）" % status,
        }],
        "errors": [],
        "degradations": [],
        "runtime": {
            "started_at": ts,
            "input_dir": input_dir,
            "output_dir": output_dir,
            "case_file": rel_display(case_path, input_dir).replace("\\", "/") if case_path else None,
            "case_error": case_err,
        },
    })

    material_index = {
        "case_id": case_id,
        "generated_at": ts,
        "inputs": inputs,
        "sources": [],
        "claims": [],
        "conflicts": [],
        "gaps": [],
    }
    contract_meta = {
        "case_id": case_id,
        "generated_at": ts,
        "fields": fields,
        "paths": cpaths,
        "source": "case.json output_contract" if isinstance(case_obj, dict)
                 and case_obj.get("output_contract") else "default contract",
    }

    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    # 早落盘：同时写七个产物骨架，保证输出契约结构完整
    _write_deliverable_skeletons(output_dir, case_id, ts, cpaths)

    if case_err and case_err != "NO_CASE":
        result["errors"].append("case parse: %s" % case_err)
        write_json(os.path.join(output_dir, "result.json"), result)
    elif case_err == "NO_CASE":
        result["degradations"].append("未发现 case.json/case.yaml/input.json（任务描述缺失）")

    return result


def _write_deliverable_skeletons(output_dir: str, case_id: str, ts: str, cpaths: dict):
    """为每个 output_contract 字段写一个合法空骨架。"""
    if "terms" in cpaths:
        write_json(os.path.join(output_dir, cpaths["terms"]),
                   {"case_id": case_id, "version": "0.1.0", "generated_at": ts, "terms": []})
    if "pending" in cpaths:
        write_json(os.path.join(output_dir, cpaths["pending"]),
                   {"case_id": case_id, "generated_at": ts, "pending": []})
    if "sources" in cpaths:
        write_json(os.path.join(output_dir, cpaths["sources"]),
                   {"case_id": case_id, "generated_at": ts, "sources": []})
    if "evidence" in cpaths:
        write_json(os.path.join(output_dir, cpaths["evidence"]),
                   {"case_id": case_id, "generated_at": ts, "evidence": []})
    if "changes" in cpaths:
        write_json(os.path.join(output_dir, cpaths["changes"]),
                   {"case_id": case_id, "generated_at": ts, "changes": []})
    if "run_log" in cpaths:
        write_json(os.path.join(output_dir, cpaths["run_log"]), {
            "case_id": case_id, "generated_at": ts,
            "steps": [{"ts": ts, "step": "init", "note": "骨架落盘，待填写运行记录"}],
            "errors": [], "degradations": [], "runtime": {},
        })
    if "summary" in cpaths:
        write_text(os.path.join(output_dir, cpaths["summary"]),
                   "# 摘要\n\n（待填写：范围、完成度、待补证与 limitations）\n")


# ---------------------------------------------------------------------------
# 产物读取
# ---------------------------------------------------------------------------

def list_items(obj, key):
    """宽容地取列表：dict[key] 或直接 list 均可。"""
    if obj is None:
        return []
    if isinstance(obj, dict):
        val = obj.get(key, [])
        return val if isinstance(val, list) else []
    if isinstance(obj, list):
        return obj
    return []


def load_deliverable(output_dir: str, rel: str):
    """加载一个 JSON 产物；不存在返回 None。"""
    if not rel:
        return None, None
    path = os.path.join(output_dir, rel)
    if not os.path.isfile(path):
        return None, None
    return read_json_safe(path)


def resolve_result_contract(result):
    """从 result.json 读取字段名 -> 产物相对路径。"""
    if not isinstance(result, dict):
        return list(DEFAULT_CONTRACT_FIELDS), dict(DEFAULT_CONTRACT_PATHS)
    fields = [k for k in DEFAULT_CONTRACT_FIELDS if k in result]
    if not fields:
        fields = list(DEFAULT_CONTRACT_FIELDS)
    cpaths = {f: result.get(f) or DEFAULT_CONTRACT_PATHS.get(f, f + ".json") for f in fields}
    return fields, cpaths


# ---------------------------------------------------------------------------
# Step 3a：证据溯源校验（引用完整性）
# ---------------------------------------------------------------------------

def validate_evidence(output_dir: str, work_dir: str):
    result_obj, _ = read_json_safe(os.path.join(output_dir, "result.json"))
    fields, cpaths = resolve_result_contract(result_obj if result_obj else {})

    terms_obj, _ = load_deliverable(output_dir, cpaths.get("terms"))
    sources_obj, _ = load_deliverable(output_dir, cpaths.get("sources"))
    evidence_obj, _ = load_deliverable(output_dir, cpaths.get("evidence"))
    pending_obj, _ = load_deliverable(output_dir, cpaths.get("pending"))
    changes_obj, _ = load_deliverable(output_dir, cpaths.get("changes"))

    terms = list_items(terms_obj, "terms")
    sources = list_items(sources_obj, "sources")
    evidence = list_items(evidence_obj, "evidence")
    pending = list_items(pending_obj, "pending")
    changes = list_items(changes_obj, "changes")

    errors, warnings = [], []
    term_map, source_map, evidence_map = {}, {}, {}
    seen_term, seen_src, seen_ev = set(), set(), set()

    for t in terms:
        tid = t.get("term_id") if isinstance(t, dict) else None
        if not tid:
            errors.append("terms: 存在缺 term_id 的条目")
            continue
        if tid in seen_term:
            errors.append("terms: 重复 term_id=%s" % tid)
        seen_term.add(tid)
        term_map[tid] = t
        for k in ("zh", "en", "definition"):
            if not (t.get(k) or "").strip():
                errors.append("term %s: 缺字段 %s" % (tid, k))
        evs = t.get("evidence_ids") or []
        if not evs:
            errors.append("term %s: evidence_ids 为空（术语必须逐条溯源）" % tid)
        for eid in evs:
            if not isinstance(eid, str) or not eid.strip():
                errors.append("term %s: evidence_ids 含空 ID" % tid)
        if t.get("status") not in TERM_STATUS:
            warnings.append("term %s: status=%s 不在标准取值内" % (tid, t.get("status")))

    for s in sources:
        sid = s.get("source_id") if isinstance(s, dict) else None
        if not sid:
            errors.append("sources: 存在缺 source_id 的条目")
            continue
        if sid in seen_src:
            errors.append("sources: 重复 source_id=%s" % sid)
        seen_src.add(sid)
        source_map[sid] = s
        st = s.get("status")
        if st not in SOURCE_STATUS:
            errors.append("source %s: 非法读取状态=%s" % (sid, st))
        if st == "read" and not (s.get("reading_scope") or "").strip():
            warnings.append("source %s: 已读但缺 reading_scope" % sid)
        if not (s.get("title") or "").strip() and not (s.get("file") or "").strip():
            warnings.append("source %s: 缺 title 与 file，难以回查" % sid)

    for ev in evidence:
        eid = ev.get("evidence_id") if isinstance(ev, dict) else None
        if not eid:
            errors.append("evidence: 存在缺 evidence_id 的条目")
            continue
        if eid in seen_ev:
            errors.append("evidence: 重复 evidence_id=%s" % eid)
        seen_ev.add(eid)
        evidence_map[eid] = ev
        src = ev.get("source_id")
        if not src:
            errors.append("evidence %s: 缺 source_id" % eid)
        elif src not in source_map:
            errors.append("evidence %s: 悬空 source_id=%s" % (eid, src))
        quote = (ev.get("quote") or "").strip()
        if quote in PLACEHOLDER_QUOTES:
            errors.append("evidence %s: quote 为空或占位符（未真正核验）" % eid)
        if not (ev.get("locator") or "").strip():
            errors.append("evidence %s: 缺 locator" % eid)
        for tid in (ev.get("term_ids") or []):
            if isinstance(tid, str) and tid and tid not in term_map:
                warnings.append("evidence %s: term_ids 含未收录 term_id=%s" % (eid, tid))

    # 双向一致性（警告级）：term.evidence_ids 应能回到 evidence，evidence.term_ids 可选
    used_ev = set()
    for tid, t in term_map.items():
        for eid in (t.get("evidence_ids") or []):
            used_ev.add(eid)
            if eid not in evidence_map:
                errors.append("term %s: 悬空 evidence_id=%s" % (tid, eid))
    for eid in seen_ev:
        if eid not in used_ev:
            warnings.append("evidence %s: 未被任何术语引用（孤立证据）" % eid)

    for p in pending:
        if not isinstance(p, dict) or not p.get("pending_id"):
            warnings.append("pending: 存在缺 pending_id 的条目")
            continue
        if p.get("reason") not in PENDING_REASONS:
            warnings.append("pending %s: reason=%s 不在标准取值内" % (p.get("pending_id"), p.get("reason")))

    for c in changes:
        if not isinstance(c, dict) or not c.get("change_id"):
            warnings.append("changes: 存在缺 change_id 的条目")
            continue
        if c.get("action") == "merge" and (not c.get("before") or not c.get("after")):
            errors.append("change %s: merge 动作缺 before/after 对照" % c.get("change_id"))

    source_map_out = []
    for tid, t in term_map.items():
        for eid in (t.get("evidence_ids") or []):
            ev = evidence_map.get(eid)
            if not ev:
                continue
            source_map_out.append({
                "term_id": tid,
                "evidence_id": eid,
                "source_id": ev.get("source_id"),
                "locator": ev.get("locator"),
                "quote": ev.get("quote"),
            })

    report = {
        "generated_at": now_iso(),
        "ok": not errors,
        "counts": {
            "terms": len(terms), "sources": len(sources),
            "evidence": len(evidence), "pending": len(pending), "changes": len(changes),
        },
        "errors": errors,
        "warnings": warnings,
        "source_map": source_map_out,
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 3b：输出契约与一致性检查
# ---------------------------------------------------------------------------

def check_consistency(output_dir: str, result_path: str, work_dir: str):
    result_obj, result_err = read_json_safe(result_path) if result_path else (None, "no result path")
    fields, cpaths = resolve_result_contract(result_obj if isinstance(result_obj, dict) else {})

    errors, warnings = [], []
    missing_files = []

    if result_err:
        errors.append("result.json 不可读：%s" % result_err)

    if not isinstance(result_obj, dict):
        errors.append("result.json 不是 JSON 对象")
    else:
        if not result_obj.get("case_id"):
            errors.append("result.json 缺 case_id")
        if result_obj.get("status") not in STATUS_VALUES:
            errors.append("result.json status=%s 非法" % result_obj.get("status"))
        if not isinstance(result_obj.get("change_log"), list) or not result_obj.get("change_log"):
            warnings.append("result.json change_log 为空（改动应留痕）")

    for f in fields:
        rel = cpaths.get(f)
        if not rel:
            errors.append("output_contract 字段 %s 无产物路径" % f)
            missing_files.append(f)
            continue
        path = os.path.join(output_dir, rel)
        if not os.path.isfile(path):
            errors.append("产物缺失：%s" % rel)
            missing_files.append(rel)
            continue
        if rel.endswith(".json"):
            obj, err = read_json_safe(path)
            if err:
                errors.append("产物 JSON 非法：%s (%s)" % (rel, err))
        else:
            text, _ = read_text_safe(path)
            if text is None or len(text.strip()) < 10:
                warnings.append("summary.md 内容过短或未填写")

    # 内容量检查：有正式内容才算 complete
    terms_obj, _ = load_deliverable(output_dir, cpaths.get("terms"))
    pending_obj, _ = load_deliverable(output_dir, cpaths.get("pending"))
    n_terms = len(list_items(terms_obj, "terms"))
    n_pending = len(list_items(pending_obj, "pending"))
    has_content = n_terms > 0 or n_pending > 0
    if not has_content:
        warnings.append("terms 与 pending 均为空：尚无任何正式产出内容")

    report = {
        "generated_at": now_iso(),
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "missing_files": missing_files,
        "all_deliverables_exist": not missing_files,
        "has_content": has_content,
        "counts": {"terms": n_terms, "pending": n_pending},
    }
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 4：合并报告回 result.json
# ---------------------------------------------------------------------------

def merge_reports(result_path: str, work_dir: str):
    result_obj, err = read_json_safe(result_path)
    if not isinstance(result_obj, dict):
        result_obj = {}
    if err:
        result_obj.setdefault("errors", []).append("merge 读取 result.json 失败：%s" % err)

    ev_report, _ = read_json_safe(os.path.join(work_dir, "evidence_report.json"))
    chk_report, _ = read_json_safe(os.path.join(work_dir, "check_report.json"))

    ev_report = ev_report if isinstance(ev_report, dict) else {}
    chk_report = chk_report if isinstance(chk_report, dict) else {}

    # 回填 source_map / uncertainty / pending_human / errors / degradations
    if ev_report.get("source_map"):
        result_obj["source_map"] = ev_report["source_map"]

    unc = list(result_obj.get("uncertainty") or [])
    for w in (ev_report.get("warnings") or []) + (chk_report.get("warnings") or []):
        if w and w not in unc:
            unc.append(w)
    for e in (ev_report.get("errors") or []) + (chk_report.get("errors") or []):
        note = "校验未通过：%s" % e
        if note not in unc:
            unc.append(note)
    result_obj["uncertainty"] = unc

    ph = list(result_obj.get("pending_human") or [])
    for missing in chk_report.get("missing_files") or []:
        note = "产物缺失需人工补：%s" % missing
        if note not in ph:
            ph.append(note)
    for e in (ev_report.get("errors") or []) + (chk_report.get("errors") or []):
        note = "需人工处理：%s" % e
        if note not in ph:
            ph.append(note)
    result_obj["pending_human"] = ph

    result_obj.setdefault("errors", [])
    result_obj.setdefault("degradations", [])

    ts = now_iso()
    cl = list(result_obj.get("change_log") or [])
    cl.append({
        "ts": ts, "step": "merge", "action": "merge_reports",
        "note": "合并 evidence/check 报告：evidence_ok=%s check_ok=%s"
                % (bool(ev_report.get("ok")), bool(chk_report.get("ok"))),
    })
    result_obj["change_log"] = cl

    # 状态收口
    prev = result_obj.get("status")
    ev_ok = bool(ev_report.get("ok"))
    chk_ok = bool(chk_report.get("ok"))
    if prev in ("insufficient_evidence", "input_error", "failed") and not ev_report and not chk_report:
        pass  # 无材料：保持诚实状态
    elif ev_ok and chk_ok and chk_report.get("has_content"):
        result_obj["status"] = "complete"
    else:
        result_obj["status"] = "partial"

    write_json(result_path, result_obj)
    return result_obj


# ---------------------------------------------------------------------------
# 最小夹具自检
# ---------------------------------------------------------------------------

def selfcheck():
    results = []
    base = tempfile.mkdtemp(prefix="term-skill-selftest-")

    # 场景 A：空输入目录
    in_a = os.path.join(base, "a-in"); os.makedirs(in_a, exist_ok=True)
    out_a = os.path.join(base, "a-out"); work_a = os.path.join(base, "a-work")
    try:
        r = bootstrap_result(in_a, out_a, work_a)
        results.append(("empty_input", r.get("status") == "insufficient_evidence"
                        and os.path.isfile(os.path.join(out_a, "result.json"))))
    except Exception as exc:  # noqa: BLE001
        results.append(("empty_input", False, str(exc)))

    # 场景 B：坏 JSON case 文件
    in_b = os.path.join(base, "b-in"); os.makedirs(in_b, exist_ok=True)
    with open(os.path.join(in_b, "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ not valid json")
    with open(os.path.join(in_b, "mat.txt"), "w", encoding="utf-8") as fh:
        fh.write("材料内容")
    out_b = os.path.join(base, "b-out"); work_b = os.path.join(base, "b-work")
    try:
        r = bootstrap_result(in_b, out_b, work_b)
        results.append(("bad_json", r.get("status") == "input_error"
                        and os.path.isfile(os.path.join(out_b, "result.json"))))
    except Exception as exc:  # noqa: BLE001
        results.append(("bad_json", False, str(exc)))

    # 场景 C：正常全流程（一条术语 + 一条证据 + 一个来源）
    in_c = os.path.join(base, "c-in"); os.makedirs(in_c, exist_ok=True)
    write_json(os.path.join(in_c, "case.json"), {
        "id": "fixture-01",
        "output_contract": {
            "terms": "terms.json", "pending": "pending.json", "sources": "sources.json",
            "evidence": "evidence.json", "changes": "changes.json",
            "run_log": "run-log.json", "summary": "summary.md",
        },
    })
    write_text(os.path.join(in_c, "source-cards", "mat.md"), "氮气吸附 BET 比表面积…")
    out_c = os.path.join(base, "c-out"); work_c = os.path.join(base, "c-work")
    try:
        bootstrap_result(in_c, out_c, work_c)
        write_json(os.path.join(out_c, "terms.json"), {
            "case_id": "fixture-01", "version": "1.0.0", "terms": [{
                "term_id": "term-001", "zh": "比表面积", "en": "specific surface area",
                "sub_field": "孔结构表征", "definition": "单位质量材料的总表面积。",
                "usage_boundary": "通常由 BET 法测定。", "aliases": ["SSA"],
                "evidence_ids": ["ev-001"], "source_ids": ["src-001"], "status": "collected",
            }],
        })
        write_json(os.path.join(out_c, "sources.json"), {
            "case_id": "fixture-01", "sources": [{
                "source_id": "src-001", "title": "示例文献", "year": 2026,
                "file": "source-cards/mat.md", "status": "read",
                "reading_scope": "source-cards/mat.md 全文",
            }],
        })
        write_json(os.path.join(out_c, "evidence.json"), {
            "case_id": "fixture-01", "evidence": [{
                "evidence_id": "ev-001", "source_id": "src-001",
                "locator": "source-cards/mat.md#p1",
                "quote": "氮气吸附 BET 比表面积",
                "term_ids": ["term-001"],
            }],
        })
        write_json(os.path.join(out_c, "pending.json"), {"case_id": "fixture-01", "pending": []})
        write_json(os.path.join(out_c, "changes.json"), {"case_id": "fixture-01", "changes": []})
        write_json(os.path.join(out_c, "run-log.json"), {
            "case_id": "fixture-01", "steps": [{"ts": now_iso(), "step": "build", "note": "fixture"}],
            "errors": [], "degradations": [], "runtime": {},
        })
        write_text(os.path.join(out_c, "summary.md"), "# 摘要\n\nfixture 正常流程验证。\n")

        ev = validate_evidence(out_c, work_c)
        chk = check_consistency(out_c, os.path.join(out_c, "result.json"), work_c)
        merged = merge_reports(os.path.join(out_c, "result.json"), work_c)
        ok = bool(ev.get("ok")) and bool(chk.get("ok")) and merged.get("status") == "complete"
        results.append(("happy_path", ok,
                        "ev_ok=%s chk_ok=%s status=%s" % (ev.get("ok"), chk.get("ok"), merged.get("status"))))
    except Exception as exc:  # noqa: BLE001
        results.append(("happy_path", False, str(exc)))

    return {
        "ok": all(r[1] for r in results),
        "results": [{"name": r[0], "ok": bool(r[1]),
                     "detail": (r[2] if len(r) > 2 else "")} for r in results],
    }


if __name__ == "__main__":
    report = selfcheck()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["ok"] else 1)
