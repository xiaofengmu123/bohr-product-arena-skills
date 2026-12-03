#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — discussion-drafting Skill 的共享实现（纯标准库、确定性优先）。

设计要点：
1. 所有文件遍历、字典键、JSON 序列化均确定（sorted 遍历、sort_keys=True、稳定 locator），
   同一输入配合环境变量 SKILL_RUN_TS 可得到字节一致的脚本侧产物。
2. 坏 JSON / 坏编码 / 空输入 / 缺文件均降级为合法 result.json，绝不抛异常退出。
3. 正文是干净的可编辑讨论正文：禁止来源标记与自评表；证据映射、运行记录归入 result.json。
4. 主张分诊采用五类（finding / open_question / recommendation / limitation /
   unsupported_hedge），对应评分维度 R1—R3。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")
TEXT_EXTS = (".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml")
BINARY_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".gif",
               ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".zip")
MATERIAL_EXTS = TEXT_EXTS + BINARY_EXTS
MAX_MATERIAL_BYTES = 2 * 1024 * 1024
MAX_PARA_CHARS = 4000
STATUS_VALUES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")
DEFAULT_CONTRACT_FIELDS = ("deliverable", "fact_source_map", "version_limits")
CATEGORIES = ("finding", "open_question", "recommendation", "limitation", "unsupported_hedge")
FIXED_FIELDS = ("case_id", "status", "sources", "uncertainty", "pending_human",
                "change_log", "runtime", "errors")
# 正文中禁止出现的来源/自评标记：正文必须是干净正文（评分维度 R4 与题面"正文不另附来源表或自评表"）
FORBIDDEN_MARKERS = ("[S:", "[C:", "【S:", "【C:", "来源表", "自评表", "证据映射",
                     "事实溯源", "溯源表", "【来源", "【证据", "material_index")
PENDING_MARKERS = ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]",
                   "【待确认】", "【缺失】", "【冲突待确认】", "【无法解析】")
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
LATIN_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-+/']*")
WORD_RANGE_RE = re.compile(r"(\d{2,6})\s*(?:字|词|words?|词数)?\s*[-–—~～至]\s*(\d{2,6})\s*(?:字|词|words?)")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def stable_dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def now_ts() -> str:
    """确定性时间戳：优先取 SKILL_RUN_TS（epoch 秒），否则当前 UTC 时间。"""
    env = os.environ.get("SKILL_RUN_TS", "").strip()
    if env:
        try:
            return datetime.fromtimestamp(float(env), tz=timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    return datetime.now(timezone.utc).isoformat()


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(stable_dumps(obj))


def read_text_safe(path: str, max_bytes: int = MAX_MATERIAL_BYTES):
    """读取文本：容错 BOM/坏编码/超限/二进制。返回 (text|None, err|None)。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, f"stat_failed:{e}"
    if size > max_bytes:
        return None, "too_large"
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, f"read_failed:{e}"
    if b"\x00" in raw[:4096]:
        return None, "binary"
    for enc in TEXT_ENCODINGS:
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1"), None


def read_json_safe(path: str):
    text, err = read_text_safe(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, f"bad_json:{e}"


def walk_files(input_dir: str, exts):
    found = []
    if not os.path.isdir(input_dir):
        return found
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for fn in sorted(files):
            if fn.lower().endswith(exts):
                found.append(os.path.join(root, fn))
    return found


def _find_named(input_dir: str, names):
    if not os.path.isdir(input_dir):
        return None
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for fn in sorted(files):
            if fn.lower() in names:
                return os.path.join(root, fn)
    return None


def find_case_file(input_dir: str):
    return _find_named(input_dir, {"case.json", "input.json", "case.input.json"})


def find_task_file(input_dir: str):
    return _find_named(input_dir, {"task.md", "task.txt", "task.json"})


def guess_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return "pdf"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".gif"):
        return "image"
    if ext in (".md", ".markdown"):
        return "markdown"
    if ext in (".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml"):
        return "text"
    if ext in (".docx", ".doc"):
        return "docx"
    if ext in (".xlsx", ".xls"):
        return "xlsx"
    if ext in (".pptx", ".ppt"):
        return "pptx"
    return "unknown"


def split_paragraphs(text: str, mat_id: str):
    paras = []
    for i, chunk in enumerate(text.split("\n\n")):
        chunk = chunk.strip()
        if not chunk:
            continue
        paras.append({
            "locator": f"{mat_id}:p{i + 1}",
            "text": chunk[:MAX_PARA_CHARS],
            "char_len": len(chunk),
        })
    return paras


def count_words(text: str) -> int:
    return len(CJK_RE.findall(text)) + len(LATIN_TOKEN_RE.findall(text))


def _walk_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _walk_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk_strings(v)


def extract_word_range(obj):
    for s in _walk_strings(obj):
        m = WORD_RANGE_RE.search(s)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None, None


# ---------------------------------------------------------------------------
# 输入解析
# ---------------------------------------------------------------------------
def extract_case_id(case_obj, case_path) -> str:
    if isinstance(case_obj, dict):
        for k in ("id", "case_id", "caseId", "caseID", "challenge_id"):
            v = case_obj.get(k)
            if v not in (None, ""):
                return str(v)
    base = os.path.basename(case_path or "case")
    return os.path.splitext(base)[0] or "case"


def extract_output_contract(case_obj):
    if not isinstance(case_obj, dict):
        return {}
    c = (case_obj.get("output_contract")
         or case_obj.get("outputContract")
         or case_obj.get("contract"))
    if isinstance(c, dict) and c:
        return dict(c)
    return {}


def contract_fields(contract):
    """返回 [(field_name, default_value), ...]，保证 deliverable 字段存在。"""
    fields = []
    has_deliverable = False
    if isinstance(contract, dict) and contract:
        for k, v in contract.items():
            fields.append((str(k), v))
            if "deliver" in str(k).lower() or "正文" in str(k) or "discussion" in str(k).lower():
                has_deliverable = True
    elif isinstance(contract, list) and contract:
        for k in contract:
            fields.append((str(k), None))
            if "deliver" in str(k).lower() or "正文" in str(k):
                has_deliverable = True
    if not fields:
        fields = [(k, None) for k in DEFAULT_CONTRACT_FIELDS]
        has_deliverable = True
    if not has_deliverable:
        fields.append(("deliverable", None))
    return fields


def resolve_deliverable_name(contract) -> str:
    name = "discussion.md"
    if isinstance(contract, dict):
        v = (contract.get("deliverable")
             or contract.get("deliverable_path")
             or contract.get("main_deliverable"))
        if isinstance(v, str) and v.strip():
            name = v.strip()
    return name


def extract_style_scope(case_obj):
    hints = {}
    if isinstance(case_obj, dict):
        for k in ("style", "文体", "scope", "范围", "word_count", "word_range",
                  "words", "target", "要求", "requirements", "output_format", "格式"):
            v = case_obj.get(k)
            if v not in (None, "", [], {}):
                hints[k] = v
    return hints


def _embedded_materials(case_obj, start_idx):
    """从 case.json 内嵌材料字段抽取材料（虚拟 locator 同样可溯源）。"""
    mats = []
    if not isinstance(case_obj, dict):
        return mats, start_idx
    src = (case_obj.get("materials")
           or case_obj.get("材料")
           or case_obj.get("records")
           or case_obj.get("notes"))
    idx = start_idx

    def _add(text, name):
        nonlocal idx
        if not isinstance(text, str) or not text.strip():
            return
        idx += 1
        mat_id = f"m{idx:02d}"
        mats.append({
            "mat_id": mat_id,
            "locator_prefix": f"embedded:{name}",
            "path": f"embedded:{name}",
            "kind": "embedded",
            "status": "ok",
            "paragraphs": split_paragraphs(text, mat_id),
            "claims": [],
            "citations": [],
        })

    if isinstance(src, dict):
        for name, val in src.items():
            if isinstance(val, str):
                _add(val, name)
            elif isinstance(val, dict):
                _add(val.get("text") or val.get("content") or val.get("body"), name)
    elif isinstance(src, list):
        for item in src:
            if isinstance(item, str):
                _add(item, f"item{idx + 1}")
            elif isinstance(item, dict):
                _add(item.get("text") or item.get("content") or item.get("body"),
                     item.get("name") or item.get("title") or f"item{idx + 1}")
    return mats, idx


def build_material_index(input_dir, case_path, task_path, case_obj):
    materials = []
    for fp in walk_files(input_dir, MATERIAL_EXTS):
        if fp == case_path or fp == task_path:
            continue
        rel = os.path.relpath(fp, input_dir).replace("\\", "/")
        idx = len(materials)
        mat_id = f"m{idx + 1:02d}"
        text, err = read_text_safe(fp)
        entry = {
            "mat_id": mat_id,
            "locator_prefix": rel,
            "path": rel,
            "kind": guess_kind(fp),
            "status": ("ok" if err is None else err),
            "paragraphs": split_paragraphs(text, mat_id) if text else [],
            "claims": [],
            "citations": [],
        }
        if err == "binary" or err == "too_large":
            entry["status"] = "needs_parse" if err == "binary" else err
        materials.append(entry)

    embedded, _ = _embedded_materials(case_obj, len(materials))
    materials.extend(embedded)
    return {
        "input_dir": input_dir,
        "materials": materials,
        "conflicts": [],
        "gaps": [],
        "generated_by": "main.py init",
    }


# ---------------------------------------------------------------------------
# Step 0 骨架落盘
# ---------------------------------------------------------------------------
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    errors = []
    case_path = find_case_file(input_dir)
    task_path = find_task_file(input_dir)

    case_obj = None
    if case_path:
        case_obj, err = read_json_safe(case_path)
        if err:
            errors.append({"file": os.path.basename(case_path), "error": err})
            case_obj = None
    else:
        errors.append("未找到 case.json / input.json")

    case_id = extract_case_id(case_obj, case_path or os.path.join(input_dir, "case.json"))
    contract = extract_output_contract(case_obj)
    fields = contract_fields(contract)
    style_scope = extract_style_scope(case_obj)
    lo, hi = extract_word_range(style_scope) or extract_word_range(contract)
    deliverable_name = resolve_deliverable_name(contract)

    index = build_material_index(input_dir, case_path, task_path, case_obj)
    n_materials = len(index.get("materials", []))

    if case_path and not case_obj:
        status = "input_error"
    elif not case_obj or n_materials == 0:
        status = "insufficient_evidence"
    else:
        status = "partial"

    result = {"case_id": case_id}
    for k, default in fields:
        result[k] = default
    if "deliverable" not in result:
        result["deliverable"] = None
    result["status"] = status
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = [{
        "ts": now_ts(), "step": "init",
        "note": f"落盘 partial 骨架；材料 {n_materials} 件；状态 {status}",
    }]
    result["runtime"] = {
        "ts": now_ts(),
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "deterministic": True,
        "determinism_note": "脚本侧产物在相同输入与 SKILL_RUN_TS 下字节一致；正文遵循固定分诊规则与模板。",
    }
    result["errors"] = errors or []

    meta = {
        "case_id": case_id,
        "case_path": (os.path.relpath(case_path, input_dir).replace("\\", "/") if case_path else None),
        "task_path": (os.path.relpath(task_path, input_dir).replace("\\", "/") if task_path else None),
        "output_contract": contract,
        "contract_fields": [k for k, _ in fields],
        "deliverable_field": "deliverable",
        "deliverable_file_name": deliverable_name,
        "style_scope": style_scope,
        "word_range": [lo, hi],
        "generated_by": "main.py init",
    }

    result_path = os.path.join(output_dir, "result.json")
    index_path = os.path.join(work_dir, "material_index.json")
    meta_path = os.path.join(work_dir, "contract_meta.json")
    write_json(result_path, result)
    write_json(index_path, index)
    write_json(meta_path, meta)

    return {
        "case_id": case_id,
        "status": status,
        "materials": n_materials,
        "contract_fields": meta["contract_fields"],
        "word_range": [lo, hi],
        "wrote": {
            "result": result_path,
            "material_index": index_path,
            "contract_meta": meta_path,
        },
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Step 3 复核
# ---------------------------------------------------------------------------
def _find_pending(text: str):
    return [m for m in PENDING_MARKERS if m in text]


def _collect_claim_ids(index):
    ids = []
    for m in (index or {}).get("materials", []):
        for c in m.get("claims", []):
            if isinstance(c, dict) and c.get("claim_id"):
                ids.append(str(c["claim_id"]))
    return set(ids)


def _validate_claims(index):
    errs, warns = [], []
    n = 0
    for m in (index or {}).get("materials", []):
        for c in m.get("claims", []):
            if not isinstance(c, dict):
                errs.append("索引中存在非对象 claim")
                continue
            n += 1
            if not c.get("claim_id"):
                errs.append("claim 缺 claim_id")
            if not c.get("locator"):
                errs.append(f"claim {c.get('claim_id', '?')} 缺 locator")
            if not c.get("quote"):
                errs.append(f"claim {c.get('claim_id', '?')} 缺逐字 quote")
            if c.get("category") not in CATEGORIES:
                warns.append(f"claim {c.get('claim_id', '?')} 类别非法: {c.get('category')}")
    return errs, warns, n


def _validate_sources(result, claim_ids):
    errs, warns = [], []
    sources = result.get("sources") or []
    if not isinstance(sources, list):
        return [f"sources 应为列表，实际 {type(sources).__name__}"], [], 0
    for i, s in enumerate(sources):
        if not isinstance(s, dict):
            warns.append(f"sources[{i}] 非对象")
            continue
        if not s.get("claim_id"):
            errs.append(f"sources[{i}] 缺 claim_id")
        elif claim_ids and s["claim_id"] not in claim_ids:
            warns.append(f"sources[{i}].claim_id 在索引中不存在: {s['claim_id']}")
        if not s.get("locator"):
            errs.append(f"sources[{i}] 缺 locator")
        if not s.get("quote"):
            errs.append(f"sources[{i}] 缺逐字 quote")
    return errs, warns, len(sources)


def check_consistency(result_path: str, index_path, work_dir: str, output_dir=None):
    rep = {"ok": True, "errors": [], "warnings": [], "checks": []}
    output_dir = output_dir or os.path.dirname(os.path.abspath(result_path))

    result, err = read_json_safe(result_path)
    if err:
        rep["errors"].append(f"result.json 不可读: {err}")
        rep["ok"] = False
        _dump_report(rep, work_dir)
        return rep
    rep["checks"].append("result_json")

    if not isinstance(result, dict):
        rep["errors"].append("result.json 顶层应为对象")
        rep["ok"] = False
        _dump_report(rep, work_dir)
        return rep

    for k in ("case_id", "status"):
        if result.get(k) in (None, ""):
            rep["errors"].append(f"result.json 缺少 {k}")
            rep["ok"] = False
    if result.get("status") not in STATUS_VALUES:
        rep["errors"].append(f"status 非法: {result.get('status')}")
        rep["ok"] = False
    for k in FIXED_FIELDS:
        if k not in result:
            rep["warnings"].append(f"result.json 缺少附加字段 {k}")

    index = None
    if index_path and os.path.exists(index_path):
        index, ierr = read_json_safe(index_path)
        if ierr:
            rep["warnings"].append(f"material_index 不可读: {ierr}")
    rep["checks"].append("material_index")

    # 证据溯源：claims 与 sources 都要有 locator + 逐字 quote
    c_errs, c_warns, n_claims = _validate_claims(index)
    rep["errors"].extend(c_errs)
    rep["warnings"].extend(c_warns)
    claim_ids = _collect_claim_ids(index)
    s_errs, s_warns, n_sources = _validate_sources(result, claim_ids)
    rep["errors"].extend(s_errs)
    rep["warnings"].extend(s_warns)
    rep["checks"].append(f"evidence(claims={n_claims},sources={n_sources})")

    # 主产物存在性 + 正文零标注 + 字数
    meta = {}
    if work_dir:
        mp = os.path.join(work_dir, "contract_meta.json")
        if os.path.exists(mp):
            meta, _ = read_json_safe(mp)
    dname = meta.get("deliverable_file_name") or "discussion.md"
    dpath = os.path.join(output_dir, dname)
    if not os.path.exists(dpath):
        rep["errors"].append(f"主产物未产出: {dname}")
        rep["ok"] = False
    else:
        text, terr = read_text_safe(dpath)
        rep["checks"].append("deliverable")
        if terr:
            rep["errors"].append(f"主产物不可读: {terr}")
            rep["ok"] = False
        elif not text or not text.strip():
            rep["errors"].append("主产物为空")
            rep["ok"] = False
        else:
            for m in FORBIDDEN_MARKERS:
                if m in text:
                    rep["errors"].append(f"正文出现来源/自评标记（应归入 result.json）: {m}")
                    rep["ok"] = False
            lo, hi = extract_word_range(meta)
            wc = count_words(text)
            if lo and wc < lo:
                rep["errors"].append(f"字数不足: {wc} < {lo}")
                rep["ok"] = False
            if hi and wc > hi:
                rep["errors"].append(f"字数超限: {wc} > {hi}")
            pending = _find_pending(text)
            if pending and not (result.get("uncertainty") or result.get("pending_human")):
                rep["warnings"].append(f"正文含待核标记 {pending} 但 uncertainty/pending_human 为空")

    # status 与 deliverable 一致
    if result.get("status") == "complete" and result.get("deliverable") in (None, "", [], {}):
        rep["errors"].append("status=complete 但 deliverable 为空")
        rep["ok"] = False

    _dump_report(rep, work_dir)
    return rep


def _dump_report(rep, work_dir):
    if work_dir:
        os.makedirs(work_dir, exist_ok=True)
        write_json(os.path.join(work_dir, "check_report.json"), rep)


# ---------------------------------------------------------------------------
# Step 4 收口
# ---------------------------------------------------------------------------
def append_log(log, step, note):
    if not isinstance(log, list):
        log = []
    log = list(log)
    log.append({"ts": now_ts(), "step": step, "note": note})
    return log


def merge_reports(result_path: str, work_dir: str):
    result, err = read_json_safe(result_path)
    if err:
        return {"ok": False, "errors": [f"result.json 不可读: {err}"]}
    if not isinstance(result, dict):
        return {"ok": False, "errors": ["result.json 顶层非对象"]}

    report = {}
    rp = os.path.join(work_dir, "check_report.json")
    if os.path.exists(rp):
        report, _ = read_json_safe(rp)

    result["change_log"] = append_log(result.get("change_log"), "merge", "合并复核报告到 result.json")

    # 回填 sources / uncertainty / version_limits（若为空则给合法空结构）
    if "sources" not in result:
        result["sources"] = []
    if "uncertainty" not in result:
        result["uncertainty"] = []
    if "pending_human" not in result:
        result["pending_human"] = []
    for k in ("fact_source_map", "version_limits"):
        if k in result and result[k] is None:
            result[k] = {} if k == "version_limits" else []

    # 状态提升：仅当无错误且 deliverable 已产出
    report_ok = bool(report.get("ok"))
    report_errs = report.get("errors") or []
    deliverable_ok = result.get("deliverable") not in (None, "", [], {})
    if report_ok and deliverable_ok and not report_errs:
        result["status"] = "complete"
    elif not report_ok:
        result["status"] = "partial" if result.get("status") == "complete" else result.get("status")

    runtime = result.get("runtime") or {}
    runtime["ts"] = now_ts()
    runtime["check_passed"] = report_ok
    runtime["check_errors"] = len(report_errs)
    result["runtime"] = runtime

    if report:
        result["check_summary"] = {
            "ok": report_ok,
            "n_errors": len(report_errs),
            "n_warnings": len(report.get("warnings") or []),
        }

    write_json(result_path, result)
    return {"ok": True, "status": result.get("status"), "check_passed": report_ok}


# ---------------------------------------------------------------------------
# 自检（最小夹具，覆盖：空输入 / 坏 JSON / 缺输入 / 确定性 / 正文零标注）
# ---------------------------------------------------------------------------
def selfcheck():
    failures = []
    steps = []
    tmp = tempfile.mkdtemp(prefix="discussion-skill-selftest-")

    def _setup(name, case_text, extra_files=None):
        root = os.path.join(tmp, name)
        inp = os.path.join(root, "input")
        out = os.path.join(root, "output")
        work = os.path.join(root, "work")
        os.makedirs(inp, exist_ok=True)
        if case_text is not None:
            with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
                f.write(case_text)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 题目\n固定题面占位。\n")
        if extra_files:
            for rel, content in extra_files.items():
                p = os.path.join(inp, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(content)
        return inp, out, work

    # 1) 正常夹具：init -> 写正文 -> check -> merge
    case_ok = json.dumps({
        "id": "fixture-c01",
        "output_contract": {
            "deliverable": None,
            "fact_source_map": [],
            "version_limits": {"style": "学术讨论", "word_range": "800-1000 字"},
        },
        "materials": {
            "记录": "本研究纳入 120 名受试者，干预组 60 例、对照组 60 例。",
            "提纲": "提纲：结果提示干预组改善；是否还有其他因素待核实。",
        },
    }, ensure_ascii=False)
    body = "研究" * 460  # 920 个 CJK 字，落在 800-1000
    inp, out, work = _setup("ok", case_ok)
    b1 = bootstrap_result(inp, out, work)
    steps.append(("init_ok", b1["status"]))
    if b1["status"] != "partial":
        failures.append("正常夹具 init 状态应为 partial")

    # 写正文 + 填 result
    with open(os.path.join(out, "discussion.md"), "w", encoding="utf-8") as f:
        f.write(body)
    rpath = os.path.join(out, "result.json")
    result, _ = read_json_safe(rpath)
    result["deliverable"] = "discussion.md"
    result["sources"] = [{
        "claim_id": "c1",
        "category": "finding",
        "locator": "embedded:记录:...",
        "quote": "本研究纳入 120 名受试者",
    }]
    write_json(rpath, result)
    rep = check_consistency(rpath, os.path.join(work, "material_index.json"), work, out)
    steps.append(("check_ok", rep["ok"]))
    if not rep["ok"]:
        failures.append("干净正文 check 应通过: " + "; ".join(rep["errors"]))
    mrep = merge_reports(rpath, work)
    steps.append(("merge_ok", mrep["status"]))
    result2, _ = read_json_safe(rpath)
    if result2["status"] != "complete":
        failures.append("正常夹具 merge 后应 complete")

    # 2) 正文零标注检测：加入 [S:] 应报错
    inp, out, work = _setup("dirty", case_ok)
    bootstrap_result(inp, out, work)
    with open(os.path.join(out, "discussion.md"), "w", encoding="utf-8") as f:
        f.write("结论 [S:c1] 显著。\n" + body)
    rpath = os.path.join(out, "result.json")
    result, _ = read_json_safe(rpath)
    result["deliverable"] = "discussion.md"
    write_json(rpath, result)
    rep = check_consistency(rpath, os.path.join(work, "material_index.json"), work, out)
    steps.append(("check_dirty_detects_marker", not rep["ok"]))
    if rep["ok"]:
        failures.append("正文出现 [S:] 标记应被检出")

    # 3) 空输入 -> insufficient_evidence，不抛异常
    inp, out, work = _setup("empty", None)
    b3 = bootstrap_result(inp, out, work)
    steps.append(("init_empty", b3["status"]))
    if b3["status"] != "insufficient_evidence":
        failures.append(f"空输入应为 insufficient_evidence，实际 {b3['status']}")

    # 4) 坏 JSON -> input_error，仍写合法 result.json
    inp, out, work = _setup("badjson", "{ not valid json")
    b4 = bootstrap_result(inp, out, work)
    steps.append(("init_badjson", b4["status"]))
    if b4["status"] != "input_error":
        failures.append(f"坏 JSON 应为 input_error，实际 {b4['status']}")
    r4, e4 = read_json_safe(os.path.join(out, "result.json"))
    if e4 or not isinstance(r4, dict) or not r4.get("case_id"):
        failures.append("坏 JSON 下 result.json 应仍为合法 JSON 且含 case_id")

    # 5) 确定性：相同输入 + 相同输出目录 + SKILL_RUN_TS，两次 init 产物字节一致
    inp, out, work = _setup("det", case_ok)
    os.environ["SKILL_RUN_TS"] = "1700000000.0"
    try:
        bootstrap_result(inp, out, work)
        snap = {}
        for rel, base in (("result.json", out), ("material_index.json", work), ("contract_meta.json", work)):
            snap[rel] = open(os.path.join(base, rel), "rb").read()
        bootstrap_result(inp, out, work)
        same = True
        for rel, base in (("result.json", out), ("material_index.json", work), ("contract_meta.json", work)):
            cur = open(os.path.join(base, rel), "rb").read()
            if cur != snap[rel]:
                same = False
                failures.append(f"确定性失败: {rel} 两次字节不一致")
        steps.append(("determinism", same))
    finally:
        os.environ.pop("SKILL_RUN_TS", None)

    return {"ok": not failures, "steps": steps, "failures": failures, "tmp": tmp}


if __name__ == "__main__":
    rep = selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True))
    raise SystemExit(0 if rep.get("ok") else 1)
