#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — "defense-revision" Skill 的共享实现（仅 Python 标准库）。

职责：鲁棒 I/O、材料发现与索引、证据溯源校验、一致性检查、报告合并、最小夹具自检。
本模块不生成任何科研内容，只做脚手架与可复核性校验；所有公开函数在异常情况下都
返回结构化报告而绝不向调用方抛未捕获异常。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 鲁棒性边界（超限跳过或截断并记录，绝不崩溃）
# ---------------------------------------------------------------------------
MAX_MATERIAL_BYTES = 2_000_000    # 单材料文件上限（2MB）
MAX_INDEXED_TEXT = 500_000        # 单材料写入索引的最大字符数
MAX_INPUT_FILES = 500             # 输入目录最多索引的文件数
MAX_DRAFT_BYTES = 2_000_000       # 修订稿读取上限

# 允许的修改/保留类别（校验时使用；未知类别降级为 other 但保留，不判错）
CHANGE_KINDS = {
    "remove_unfounded_hedge",      # 删除无据疑虑
    "tighten_overclaim_retract",   # 收紧"先立后否"的强主张
    "remove_empty_concession",     # 删除空泛退让/反复削弱已有发现
    "restore_grounded_claim",      # 恢复被过度削弱、材料中有据的发现
    "clarify_necessary_limit",     # 澄清并保留必要限定
    "preserve_negative_result",    # 保留阴性结果
    "preserve_reported_limit",     # 保留研究明确报告的限制
    "preserve_recommendation",     # 保留作者后续建议
    "preserve_out_of_scope",       # 保留授权/锁定范围外文本（忠实于输入）
    "other",
}

# 待人工确认的转义标记：出现即视为"未取得逐字依据"，计入 uncertainty，不视为编造。
ESCAPE_MARKERS = ("[待确认]", "[无法解析]", "[缺失]", "[冲突待确认]", "[待核]")

RE_MARKER = re.compile(r"\[([CP]):([A-Za-z0-9][A-Za-z0-9_.\-]{0,63})\]")

ALLOWED_EXTENSIONS = {
    ".md", ".txt", ".rst", ".text", ".markdown", ".json", ".yaml", ".yml", ".csv", ".tsv", ".pdf",
}


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


def read_text_file(path, max_bytes=MAX_MATERIAL_BYTES):
    """鲁棒读取 UTF-8 文本：BOM 容错、坏编码逐级降级，超大文件跳过并记录。"""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return {"ok": False, "text": "", "size": 0, "encoding": None,
                "skipped": False, "error": "stat: %s" % exc}
    if size == 0:
        return {"ok": True, "text": "", "size": 0, "encoding": "empty",
                "skipped": False, "error": None}
    if size > max_bytes:
        return {"ok": False, "text": "", "size": size, "encoding": None,
                "skipped": True, "error": "oversize(%d>%d)" % (size, max_bytes)}
    data, enc, err = None, None, None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
            data = raw.decode(enc)
            err = None
            break
        except (UnicodeDecodeError, LookupError) as exc:
            err = str(exc)
            continue
    if data is None:
        # latin-1 对任意字节序列都能解码，作为最终兜底，绝不崩溃
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
            data = raw.decode("latin-1", errors="replace")
            enc, err = "latin-1", "fallback latin-1 replace"
        except OSError as exc:
            return {"ok": False, "text": "", "size": size, "encoding": None,
                    "skipped": False, "error": "read: %s" % exc}
    return {"ok": True, "text": data, "size": size, "encoding": enc,
            "skipped": False, "error": err}


def read_json_file(path):
    """鲁棒解析 JSON：返回 (对象, 错误)；失败时对象为 None 且不抛异常。"""
    res = read_text_file(path, max_bytes=MAX_MATERIAL_BYTES)
    if not res["ok"]:
        return None, res["error"]
    try:
        return json.loads(res["text"]), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad json: %s" % exc


def write_json(path, obj):
    """原子写盘（先写临时文件再替换），失败返回错误字符串，成功返回 None。"""
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
        return None
    except OSError as exc:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        return "write: %s" % exc


def _walk_files(root):
    """递归收集输入文件（相对路径），超量截断并记录，绝不抛异常。"""
    out, overflow = [], False
    try:
        for base, _dirs, files in os.walk(root):
            for name in files:
                full = os.path.join(base, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                out.append(rel)
                if len(out) >= MAX_INPUT_FILES:
                    return out, True
    except OSError as exc:
        return out, "walk: %s" % exc
    return out, overflow


def discover_input(input_dir):
    """发现 /input 下的 case.json、task.md 与材料文件；不假设固定键名。"""
    files, overflow = _walk_files(input_dir)
    case_path, task_path = None, None
    materials = []
    for rel in files:
        base = os.path.basename(rel)
        lower = base.lower()
        top = "/" not in rel
        if case_path is None and top and lower == "case.json":
            case_path = rel
        elif case_path is None and top and lower.startswith("case") and lower.endswith(".json"):
            case_path = rel
        elif task_path is None and top and lower == "task.md":
            task_path = rel
        elif rel.split("/", 1)[0] in ("materials", "material", "cases") or \
                (top and lower != "case.json" and lower != "task.md"):
            if lower.endswith(tuple(sorted(ALLOWED_EXTENSIONS))):
                materials.append(rel)
    return {"case_path": case_path, "task_path": task_path,
            "materials": sorted(materials), "overflow": overflow}


def _extract_pdf_text(path):
    """尽力用 pdftotext 提取 PDF；缺失/失败返回 None，绝不抛异常。"""
    tool = shutil.which("pdftotext")
    if not tool:
        return None, "pdftotext not found"
    try:
        proc = subprocess.run(
            [tool, "-enc", "UTF-8", path, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout.decode("utf-8", errors="replace"), None
        return None, "pdftotext exit %s" % proc.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "pdftotext: %s" % exc


def index_material(input_dir, rel):
    """把单个材料转成索引条目（含原文文本，超长截断并标记）。"""
    full = os.path.join(input_dir, rel)
    ext = os.path.splitext(rel)[1].lower()
    item = {"path": rel, "kind": "material", "status": "indexed",
            "size": 0, "encoding": None, "text": "", "truncated": False, "error": None}
    try:
        item["size"] = os.path.getsize(full)
    except OSError as exc:
        item["status"], item["error"] = "parse_error", "stat: %s" % exc
        return item
    if item["size"] > MAX_MATERIAL_BYTES:
        item["status"], item["error"] = "skipped", "oversize"
        return item

    if ext == ".pdf":
        text, err = _extract_pdf_text(full)
        if text is None:
            item["status"], item["error"] = "parse_error", err or "pdf parse failed"
            return item
        item["encoding"] = "pdf/pdftotext"
        item["text"] = text
    elif ext == ".json":
        obj, err = read_json_file(full)
        if obj is None:
            item["status"], item["error"] = "parse_error", err or "bad json"
            return item
        item["encoding"] = "utf-8"
        item["text"] = json.dumps(obj, ensure_ascii=False, indent=2)
    else:
        res = read_text_file(full)
        if not res["ok"]:
            item["status"], item["error"] = "parse_error", res["error"]
            return item
        item["encoding"] = res["encoding"]
        item["text"] = res["text"]

    if len(item["text"]) > MAX_INDEXED_TEXT:
        item["text"] = item["text"][:MAX_INDEXED_TEXT]
        item["truncated"] = True
        item["error"] = "truncated(%d chars)" % len(item["text"])
    return item


def derive_case_id(input_dir, case_obj, case_path):
    for key in ("id", "case_id", "challenge_id"):
        val = case_obj.get(key) if isinstance(case_obj, dict) else None
        if isinstance(val, str) and val.strip():
            return val.strip()
    if case_path:
        stem = os.path.splitext(os.path.basename(case_path))[0]
        if stem and stem != "case":
            return stem
    base = os.path.basename(os.path.abspath(input_dir))
    return base or "unknown"


def _empty_result(case_id, status, note):
    now = utcnow_iso()
    return {
        "case_id": case_id,
        "status": status,
        "result": {"text": None, "format": "markdown"},
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "uncertainty": [],          # 与 uncertainties 保持同步的别名，兼容两种读取口径
        "pending_human": [],
        "change_log": [{"ts": now, "step": "init", "note": note}],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": now, "last_updated_at": now},
    }


def bootstrap(input_dir, output_dir, work_dir):
    """Step 0：落盘 contract_meta.json、material_index.json 与 partial 版 result.json。

    始终返回报告 dict，绝不抛异常；空输入/坏 JSON/缺输入都写入合法结果并如实标状态。
    """
    ts = utcnow_iso()
    for d in (output_dir, work_dir):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "status": "failed",
                    "error": "mkdir %s: %s" % (d, exc)}

    disc = discover_input(input_dir)
    case_obj, case_err = None, None
    if disc["case_path"]:
        case_obj, case_err = read_json_file(os.path.join(input_dir, disc["case_path"]))
    case_id = derive_case_id(input_dir, case_obj, disc["case_path"])

    materials = [index_material(input_dir, rel) for rel in disc["materials"]]
    indexed = [m for m in materials if m["status"] == "indexed"]
    parse_errors = [m for m in materials if m["status"] != "indexed"]

    # 状态判定：诚实反映输入完整度
    if case_err:
        status, note = "input_error", "case.json 解析失败：%s" % case_err
    elif not indexed and not disc["materials"]:
        status, note = "insufficient_evidence", "未发现任何可索引材料"
    else:
        status, note = "partial", "骨架已落盘，等待证据抽取与成稿"

    result = _empty_result(case_id, status, note)
    result["errors"] = [{"ts": ts, "where": "case.json", "error": case_err}] if case_err else []
    if disc["overflow"]:
        result["degradations"].append(
            {"ts": ts, "scope": "input_discovery",
             "note": "输入文件数超过上限 %d，已截断" % MAX_INPUT_FILES})
    for m in parse_errors:
        result["degradations"].append(
            {"ts": ts, "scope": "material", "path": m["path"],
             "note": m["error"] or m["status"]})
    result["sources"] = [
        {"id": "mat:%s" % i, "path": m["path"], "kind": "material",
         "status": m["status"], "encoding": m.get("encoding"), "size": m["size"]}
        for i, m in enumerate(materials)
    ]

    contract = {
        "case_id": case_id,
        "case_path": disc["case_path"],
        "task_path": disc["task_path"],
        "output_contract": {
            "case_id": "string",
            "result.text": "string",   # 完整修订后的讨论正文
            "evidence": "array",        # 每处改动/保留的溯源记录
            "status": "string",
            "uncertainties": "array",
        },
        "material_count": len(materials),
        "indexed_count": len(indexed),
        "parse_error_count": len(parse_errors),
        "discovery": {"overflow": disc["overflow"]},
    }
    index = {
        "case_id": case_id,
        "created_at": ts,
        "materials": materials,
        "gaps": [{"path": m["path"], "note": m["error"]} for m in parse_errors],
        "errors": [],
    }

    errs = []
    errs.append(write_json(os.path.join(work_dir, "contract_meta.json"), contract))
    errs.append(write_json(os.path.join(work_dir, "material_index.json"), index))
    errs.append(write_json(os.path.join(output_dir, "result.json"), result))
    write_errors = [e for e in errs if e]
    if write_errors:
        result["errors"].append({"ts": utcnow_iso(), "where": "write", "error": "; ".join(write_errors)})
        result["status"] = "failed"

    report = {
        "ok": not write_errors,
        "case_id": case_id,
        "status": result["status"],
        "case_path": disc["case_path"],
        "task_path": disc["task_path"],
        "materials_found": len(materials),
        "materials_indexed": len(indexed),
        "materials_parse_errors": len(parse_errors),
        "files_written": {
            "contract_meta": os.path.join(work_dir, "contract_meta.json"),
            "material_index": os.path.join(work_dir, "material_index.json"),
            "result": os.path.join(output_dir, "result.json"),
        },
        "degradations": result["degradations"],
    }
    if write_errors:
        report["error"] = "; ".join(write_errors)
    return report


def _load_or_default(path, default, kind):
    obj, err = read_json_file(path)
    if obj is None:
        return default, err
    return obj, None


def extract_markers(text):
    """从修订稿文本提取 [C:change_id] 与 [P:keep_id] 标记。"""
    seen = []
    for m in RE_MARKER.finditer(text or ""):
        seen.append({"prefix": m.group(1), "id": m.group(2)})
    return seen


def validate_evidence(draft_path, index_path, work_dir, evidence_path=None):
    """证据溯源校验：标记 ↔ 证据记录对称、每条含 locator + 逐字 quote。

    硬错误（阻止 complete）：悬空标记、记录缺 locator/quote、重复 change_id。
    警告（记录但不阻止 complete）：quote 在索引中未逐字命中（可能被截断/转写）。
    """
    evidence_path = evidence_path or os.path.join(work_dir, "evidence.json")
    draft_res = read_text_file(draft_path, max_bytes=MAX_DRAFT_BYTES)
    index, ierr = _load_or_default(index_path, {}, "index")
    evidence, eerr = _load_or_default(evidence_path, [], "evidence")

    errors, warnings = [], []
    if draft_res["error"] and not draft_res["ok"]:
        errors.append("draft 读取失败：%s" % draft_res["error"])
    if ierr:
        errors.append("索引读取失败：%s" % ierr)
    if eerr:
        errors.append("evidence.json 读取失败：%s" % eerr)

    markers = extract_markers(draft_res["text"])
    marker_ids = [x["id"] for x in markers if x["prefix"] == "C"]
    keep_ids = [x["id"] for x in markers if x["prefix"] == "P"]

    if not isinstance(evidence, list):
        evidence, errors = [], errors + ["evidence.json 不是数组"]
    ev_by_id = {}
    for i, rec in enumerate(evidence):
        if not isinstance(rec, dict):
            errors.append("evidence[%d] 不是对象" % i)
            continue
        cid = rec.get("change_id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append("evidence[%d] 缺 change_id" % i)
            continue
        if cid in ev_by_id:
            errors.append("change_id 重复：%s" % cid)
        ev_by_id[cid] = rec

    for cid in marker_ids:
        if cid not in ev_by_id:
            errors.append("悬空标记 [C:%s]：无对应证据记录" % cid)
    for cid in ev_by_id:
        if cid not in marker_ids and cid not in keep_ids:
            warnings.append("证据记录 %s 未在修订稿中被 [C:]/[P:] 引用" % cid)

    big_text = _normalize(" ".join(
        _normalize(m.get("text", "")) for m in (index.get("materials") or [])
        if isinstance(m, dict)))
    quoted, escaped, missing_quote = [], [], []
    for cid, rec in ev_by_id.items():
        loc = rec.get("locator")
        q = rec.get("quote")
        if not isinstance(loc, str) or not loc.strip():
            errors.append("evidence[%s] 缺 locator" % cid)
        if not isinstance(q, str) or not q.strip():
            errors.append("evidence[%s] 缺逐字 quote" % cid)
        elif any(q.strip().startswith(mk) for mk in ESCAPE_MARKERS) or \
                q.strip() in ESCAPE_MARKERS:
            escaped.append(cid)
        else:
            quoted.append(cid)
            if big_text and _normalize(q) not in big_text:
                warnings.append("evidence[%s] 的 quote 未在索引中逐字命中（可能被截断或转写）" % cid)

    for cid in ev_by_id:
        if cid not in quoted and cid not in escaped:
            missing_quote.append(cid)

    report = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "change_markers": len(marker_ids),
            "keep_markers": len(keep_ids),
            "evidence_records": len(ev_by_id),
            "quoted": len(quoted),
            "escaped": len(escaped),
            "quote_not_found": len(warnings),
        },
        "escaped_ids": escaped,
    }
    err = write_json(os.path.join(work_dir, "evidence_report.json"), report)
    if err:
        report["errors"].append("写 evidence_report 失败：%s" % err)
        report["ok"] = False
    return report


def check_consistency(draft_path=None, index_path=None, result_path=None, work_dir=None):
    """一致性三查：result.json 合法、result.text 已产出、uncertainty 覆盖待核标记、状态诚实。"""
    result_path = result_path or os.path.join(work_dir or "", "..", "output", "result.json")
    work_dir = work_dir or os.path.dirname(result_path)
    result, rerr = _load_or_default(result_path, None, "result")
    errors, warnings = [], []

    if result is None:
        errors.append("result.json 缺失或非法：%s" % (rerr or "unknown"))
        result = {}
    if not isinstance(result.get("case_id"), str) or not result["case_id"].strip():
        errors.append("case_id 缺失或为空")

    text = (result.get("result") or {}).get("text") if isinstance(result.get("result"), dict) else None
    if not isinstance(text, str) or not text.strip():
        errors.append("result.text 为空：尚未产出完整修订稿")
    elif text.strip() in ("null", "None", ""):
        errors.append("result.text 为空")

    ev = result.get("evidence")
    if not isinstance(ev, list):
        errors.append("evidence 字段缺失或不是数组")

    status = result.get("status")
    if status not in ("complete", "partial", "insufficient_evidence", "input_error", "failed"):
        warnings.append("status 取值异常：%r" % status)

    cl = result.get("change_log")
    if not isinstance(cl, list) or not cl:
        errors.append("change_log 缺失：未留痕")

    # uncertainty 覆盖：evidence 中的转义标记必须全部进入 uncertainties
    un = result.get("uncertainties") or result.get("uncertainty") or []
    esc_ids = set()
    for rec in (ev or []):
        if isinstance(rec, dict):
            q = rec.get("quote")
            if isinstance(q, str) and q.strip() in ESCAPE_MARKERS:
                esc_ids.add(rec.get("change_id"))
    un_text = _normalize(json.dumps(un, ensure_ascii=False))
    uncovered = [cid for cid in esc_ids if not any(cid and cid in _normalize(u) for u in un)]
    if uncovered:
        errors.append("uncertainties 未覆盖转义标记：%s" % ", ".join(sorted(uncovered)))

    honest = True
    if status == "complete" and (not text or not ev):
        errors.append("status=complete 但 result.text/evidence 未产出，状态不诚实")
        honest = False
    if status == "insufficient_evidence" and text:
        warnings.append("status=insufficient_evidence 但已有 result.text，请核对状态")

    report = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "has_result_text": bool(text),
            "evidence_count": len(ev) if isinstance(ev, list) else 0,
            "change_log_entries": len(cl) if isinstance(cl, list) else 0,
            "uncertainty_count": len(un),
            "status": status,
        },
    }
    err = write_json(os.path.join(work_dir, "check_report.json"), report)
    if err:
        report["errors"].append("写 check_report 失败：%s" % err)
        report["ok"] = False
    return report


def merge_reports(result_path, work_dir):
    """把 evidence/check 报告合并回 result.json，并按规则提升/保持状态。"""
    result, rerr = _load_or_default(result_path, None, "result")
    ev_report, _ = _load_or_default(os.path.join(work_dir, "evidence_report.json"), {}, "evidence_report")
    chk_report, _ = _load_or_default(os.path.join(work_dir, "check_report.json"), {}, "check_report")

    if result is None:
        return {"ok": False, "error": "result.json 不可读：%s" % (rerr or "unknown")}
    ts = utcnow_iso()
    result.setdefault("errors", [])
    result.setdefault("degradations", [])
    result.setdefault("uncertainties", [])
    result.setdefault("pending_human", [])
    result.setdefault("change_log", [])

    # 折叠错误与转义标记
    for e in (ev_report.get("errors") or []) + (chk_report.get("errors") or []):
        if e not in result["errors"]:
            result["errors"].append({"ts": ts, "note": e})
    for cid in (ev_report.get("escaped_ids") or []):
        rec = _find_evidence(result, cid)
        u = {"ts": ts, "change_id": cid, "note": "逐字依据缺失，标 [待确认]/[无法解析] 等待人工复核"}
        if rec is not None:
            u["quote"] = rec.get("quote")
        if not any(x.get("change_id") == cid for x in result["uncertainties"]):
            result["uncertainties"].append(u)

    # 同步别名 uncertainties <-> uncertainty
    result["uncertainty"] = result["uncertainties"]

    text = (result.get("result") or {}).get("text") if isinstance(result.get("result"), dict) else None
    now_status = result.get("status")
    if rerr is None and isinstance(text, str) and text.strip() and \
            ev_report.get("ok") and chk_report.get("ok") and \
            not result.get("errors") and now_status not in ("insufficient_evidence", "input_error", "failed"):
        new_status = "complete"
    else:
        new_status = now_status or "partial"
    if new_status != now_status:
        result["change_log"].append(
            {"ts": ts, "step": "merge",
             "note": "status %s -> %s（ev_ok=%s, chk_ok=%s）" % (
                 now_status, new_status, ev_report.get("ok"), chk_report.get("ok"))})
    result["status"] = new_status
    result["runtime"]["last_updated_at"] = ts
    result["change_log"].append(
        {"ts": ts, "step": "merge", "note": "合并 evidence/check 报告"})

    err = write_json(result_path, result)
    report = {
        "ok": err is None,
        "case_id": result.get("case_id"),
        "status": result["status"],
        "error_count": len(result["errors"]),
        "uncertainty_count": len(result["uncertainties"]),
        "change_log_entries": len(result["change_log"]),
    }
    if err:
        report["error"] = err
    return report


def _find_evidence(result, cid):
    for rec in (result.get("evidence") or []):
        if isinstance(rec, dict) and rec.get("change_id") == cid:
            return rec
    return None


# ---------------------------------------------------------------------------
# 最小夹具自检：空输入 / 坏 JSON / 正常流程 三种场景
# ---------------------------------------------------------------------------
def selfcheck():
    """在临时目录跑全流程夹具；返回 {'ok': bool, ...}，供 selftest.py 判定退出码。"""
    details = []
    tmp = tempfile.mkdtemp(prefix="defense-revision-selfcheck-")
    try:
        # 场景 1：空输入目录
        empty_in = os.path.join(tmp, "empty-in")
        os.makedirs(empty_in)
        r = bootstrap(empty_in, os.path.join(tmp, "empty-out"), os.path.join(tmp, "empty-work"))
        res, _ = read_json_file(os.path.join(tmp, "empty-out", "result.json"))
        ok1 = (res is not None and res.get("status") == "insufficient_evidence" and r["ok"])
        details.append({"scenario": "empty_input", "ok": ok1, "status": res and res.get("status")})

        # 场景 2：坏 JSON case
        bad_in = os.path.join(tmp, "bad-in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        r = bootstrap(bad_in, os.path.join(tmp, "bad-out"), os.path.join(tmp, "bad-work"))
        res, _ = read_json_file(os.path.join(tmp, "bad-out", "result.json"))
        ok2 = bool(res is not None and res.get("status") == "input_error" and r["ok"] and res.get("errors"))
        details.append({"scenario": "bad_json", "ok": ok2, "status": res and res.get("status")})

        # 场景 3：正常全流程
        good_in = os.path.join(tmp, "good-in")
        os.makedirs(os.path.join(good_in, "materials"))
        with open(os.path.join(good_in, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": "fixture-case-01",
                       "output_contract": {"result.text": "string", "evidence": "array",
                                           "status": "string", "uncertainties": "array"}}, fh)
        with open(os.path.join(good_in, "materials", "research_record.md"), "w", encoding="utf-8") as fh:
            fh.write("# 研究记录\n\n设计为 non-randomized design，样本 n=42。\n主要结果为阴性结果：组间差异 p=0.41。\n")
        with open(os.path.join(good_in, "materials", "draft.md"), "w", encoding="utf-8") as fh:
            fh.write("# 原稿\n\nOur findings may possibly suggest a trend, although we cannot rule out that this is entirely false.\n")
        with open(os.path.join(good_in, "materials", "requirements.md"), "w", encoding="utf-8") as fh:
            fh.write("# 编辑要求\n\n删除无据疑虑，保留非随机设计与阴性结果。\n")

        good_out, good_work = os.path.join(tmp, "good-out"), os.path.join(tmp, "good-work")
        r = bootstrap(good_in, good_out, good_work)
        res, _ = read_json_file(os.path.join(good_out, "result.json"))
        ok3a = (res is not None and res.get("status") == "partial" and res.get("case_id") == "fixture-case-01")

        rev_path = os.path.join(good_out, "revision.md")
        with open(rev_path, "w", encoding="utf-8") as fh:
            fh.write("# 修订稿\n\n## 修订正文\n\nOur findings showed no between-group difference (p=0.41).\n\n"
                     "## 主要改动说明\n\n| 编号 | 类别 | 原文 | 改后 | 依据 |\n"
                     "|-|-|-|-|-|\n| [C:c1] | remove_unfounded_hedge | may possibly suggest | showed | research_record.md#L3 |\n")
        with open(os.path.join(good_work, "evidence.json"), "w", encoding="utf-8") as fh:
            json.dump([{"change_id": "c1", "kind": "remove_unfounded_hedge",
                        "original": "may possibly suggest", "revised": "showed",
                        "reason": "无据疑虑，改为材料支撑的表述",
                        "locator": "materials/research_record.md#L3",
                        "quote": "阴性结果：组间差异 p=0.41"}], fh, ensure_ascii=False)

        ev = validate_evidence(rev_path, os.path.join(good_work, "material_index.json"), good_work)
        ok3b = ev.get("ok") is True

        res["result"] = {"text": "Our findings showed no between-group difference (p=0.41).", "format": "markdown"}
        res["evidence"] = [{"change_id": "c1", "kind": "remove_unfounded_hedge",
                            "original": "may possibly suggest", "revised": "showed",
                            "reason": "无据疑虑", "locator": "materials/research_record.md#L3",
                            "quote": "阴性结果：组间差异 p=0.41"}]
        write_json(os.path.join(good_out, "result.json"), res)
        chk = check_consistency(draft_path=rev_path, index_path=os.path.join(good_work, "material_index.json"),
                                result_path=os.path.join(good_out, "result.json"), work_dir=good_work)
        ok3c = chk.get("ok") is True
        merged = merge_reports(os.path.join(good_out, "result.json"), good_work)
        final, _ = read_json_file(os.path.join(good_out, "result.json"))
        ok3d = (merged.get("ok") is True and final.get("status") == "complete")
        details.append({"scenario": "full_flow", "ok": bool(ok3a and ok3b and ok3c and ok3d),
                        "status": final and final.get("status"),
                        "evidence_ok": ev.get("ok"), "check_ok": chk.get("ok")})
    except Exception as exc:  # noqa: BLE001 —— 自检本身绝不让进程崩溃
        details.append({"scenario": "selfcheck_exception", "ok": False, "error": repr(exc)})
    finally:
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except OSError:
            pass

    return {"ok": all(d.get("ok") for d in details), "details": details}
