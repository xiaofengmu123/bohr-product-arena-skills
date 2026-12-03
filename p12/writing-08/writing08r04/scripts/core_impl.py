#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库 Skill 的共享实现（仅 Python 标准库）。

职责：
  1. 输入发现与案例分类（C01 核校 / C02 建表 / C03 维护）
  2. 落盘 result.json 骨架 + material_index.json + contract_meta.json
  3. 术语—证据—来源三向一致性校验（locator + 逐字 quote）
  4. 报告合并与状态提升（complete / partial / insufficient_evidence / input_error / failed）
  5. 最小夹具自检

本模块不生成任何科研内容，只做结构落盘与校验；术语、定义、边界、证据
由调用方（Agent）依据真实材料写入 /app/work/ 草稿后经 merge 收敛到 /app/output/。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# 缺省输出契约：题面示范的 7 个业务产物。若 case.json 显式给出 output_contract，
# 以其为准（原样保留未知键），本缺省只作兜底。
DEFAULT_OUTPUT_CONTRACT = {
    "terms": {"type": "json", "file": "terms.json", "required": True,
              "desc": "术语表：稳定ID、中英文、子方向、简要定义、使用边界、别名、证据ID、收录状态"},
    "pending": {"type": "json", "file": "pending.json", "required": True,
                "desc": "待补证表：无法确认条目 + 原因 + 关联"},
    "sources": {"type": "json", "file": "sources.json", "required": True,
                "desc": "来源：文献标识、真实原文短引文、具体位置、实际阅读范围、条目关联"},
    "evidence": {"type": "json", "file": "evidence.json", "required": True,
                 "desc": "证据：locator + 逐字 quote + 支持角色（定义/用法/对应/边界）"},
    "changes": {"type": "json", "file": "changes.json", "required": True,
                "desc": "变更：合并/修订/新增/弃用的前后值与依据"},
    "run_log": {"type": "json", "file": "run-log.json", "required": True,
                "desc": "运行记录：执行条件、实际工具、步骤、未完成部分"},
    "summary": {"type": "md", "file": "summary.md", "required": True,
                "desc": "可读总结：完成范围、limitations、待办"},
}

# result.json 保留键（固定附加字段，不参与 output_contract 回填碰撞）
RESERVED_RESULT_KEYS = {
    "case_id", "status", "deliverables", "sources", "uncertainty",
    "pending_human", "change_log", "errors", "degradations", "runtime",
}

# 校验时要求的最小字段
TERM_REQUIRED = ["term_id", "zh", "en", "definition", "usage_boundary", "evidence_ids"]
EVIDENCE_REQUIRED = ["evidence_id", "source_id", "locator", "quote"]
SOURCE_REQUIRED = ["source_id", "read_scope", "status"]
PENDING_REQUIRED = ["pending_id", "reason"]
CHANGE_REQUIRED = ["change_id", "step"]

# 逐字 quote 不允许出现的占位符（未解析必须显式进 uncertainty）
QUOTE_PLACEHOLDERS = ("[无法解析]", "[待补证]", "[缺失]", "not_reported", "unknown")

VALID_TERM_STATUS = {"collected", "revised", "deprecated", "rejected"}
VALID_SOURCE_STATUS = {"read", "unread", "missing", "access_failed", "concept_mismatch"}
VALID_READ_SCOPE = {"full", "abstract", "excerpt", "unread"}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_ts() -> str:
    """UTC ISO 时间戳（确定性可复现，不依赖本地时区）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str) -> str:
    """文件 SHA-256；读取失败返回空串（不抛异常）。"""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def load_json_safe(path: str):
    """读取 JSON：utf-8-sig 容错 BOM/坏编码/坏 JSON。返回 (obj, error)。"""
    if not path or not os.path.isfile(path):
        return None, f"file not found: {path}"
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except UnicodeDecodeError as e:
        return None, f"decode error: {e}"
    except json.JSONDecodeError as e:
        return None, f"json error: {e}"
    except OSError as e:
        return None, f"io error: {e}"


def write_json(obj, path: str) -> str:
    """写 JSON（ensure_ascii=False，缩进 2）。返回绝对路径；异常上抛由调用方兜底。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)


def read_text_safe(path: str, limit: int = 4000):
    """读取文本前 limit 字节（utf-8-sig）。返回 (text, error)。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(limit), None
    except (OSError, UnicodeDecodeError) as e:
        return "", str(e)


def ext_of(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def basename_lower(path: str) -> str:
    return os.path.basename(path).lower()


# ---------------------------------------------------------------------------
# 输入发现与分类
# ---------------------------------------------------------------------------

# 单文件大小上限：超过只登记元数据，不读内容，避免大二进制拖垮运行
MAX_FILE_BYTES = 2 * 1024 * 1024

TEXT_EXTS = {".json", ".md", ".txt", ".csv", ".yaml", ".yml", ".xml", ".tsv"}


def discover_input(input_dir: str):
    """递归列出输入目录文件（≤MAX_FILE_BYTES 登记，超限标记 oversized）。"""
    files = []
    if not os.path.isdir(input_dir):
        return files, f"input dir missing: {input_dir}"
    for root, _dirs, names in os.walk(input_dir):
        for n in sorted(names):
            full = os.path.join(root, n)
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            files.append({
                "rel_path": os.path.relpath(full, input_dir).replace("\\", "/"),
                "abs_path": os.path.abspath(full),
                "size": size,
                "ext": ext_of(n),
                "sha256": sha256_file(full) if 0 <= size <= MAX_FILE_BYTES else "",
                "oversized": size > MAX_FILE_BYTES,
            })
    return files, None


def classify_file(rel_path: str) -> str:
    """按文件名把材料归类到业务类型；无法识别返回 unknown（不凭文件名补内容）。"""
    p = basename_lower(rel_path)
    d = rel_path.lower().replace("\\", "/")
    if p == "case.json" or p == "input.json":
        return "case_meta"
    if p == "task.md":
        return "task"
    if p == "brief.json":
        return "brief"
    if "existing-library" in p or "existing_terms" in p or "old-terms" in p:
        return "existing_table"
    if "existing-evidence" in p or "existing_evidence" in p:
        return "existing_evidence"
    if "provenance" in p:
        return "provenance"
    if "change-request" in p or "change_request" in p:
        return "change_request"
    if p == "sources.json" or p == "source-index.json":
        return "sources"
    if "/source-cards/" in d or "\\source-cards\\" in d or p.endswith(("-card.md", "-card.json")):
        return "source_card"
    if p.endswith(".pdf"):
        return "material_pdf"
    if ext_of(p) in TEXT_EXTS:
        return "material_text"
    return "unknown"


def infer_case_type(files) -> str:
    """按材料特征推断 C01/C02/C03；无法确定返回 unknown。"""
    kinds = {f.get("kind") for f in files}
    names = " ".join(basename_lower(f["rel_path"]) for f in files)
    if "existing_table" in kinds or "existing_evidence" in kinds or "existing-library" in names:
        if "change_request" in kinds or "change-request" in names:
            return "C03"
        return "C01"
    if "change_request" in kinds or "change-request" in names:
        return "C03"
    if "brief" in kinds or "brief.json" in names:
        return "C02"
    return "unknown"


def extract_case_id(input_dir: str, case_data) -> str:
    """从 case.json 取 id/case_id，缺省用 case.json 所在目录名，再退化为文件名。"""
    if isinstance(case_data, dict):
        for k in ("id", "case_id", "caseId"):
            v = case_data.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    p = os.path.join(input_dir, "case.json")
    if os.path.isfile(p):
        return "case-" + os.path.basename(os.path.dirname(os.path.abspath(input_dir)))
    return "unknown-case"


def extract_output_contract(case_data) -> dict:
    """从 case.json 取 output_contract；缺失用 DEFAULT_OUTPUT_CONTRACT。"""
    if isinstance(case_data, dict):
        oc = case_data.get("output_contract")
        if isinstance(oc, dict) and oc:
            return oc
    return dict(DEFAULT_OUTPUT_CONTRACT)


# ---------------------------------------------------------------------------
# Step 0：骨架落盘
# ---------------------------------------------------------------------------

def build_result_skeleton(case_id: str, output_contract: dict, errors=None,
                          degradations=None, extra=None):
    """构造 result.json 骨架：case_id + output_contract 字段描述 + 固定字段。"""
    deliverables = {}
    for k, spec in output_contract.items():
        spec = spec if isinstance(spec, dict) else {}
        deliverables[k] = {
            "field": k,
            "file": spec.get("file", f"{k}.json"),
            "type": spec.get("type", "json"),
            "required": bool(spec.get("required", True)),
            "path": None,
            "count": None,
            "produced": False,
        }
    result = {
        "case_id": case_id,
        "status": "partial",
        "deliverables": deliverables,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [],
        "errors": errors or [],
        "degradations": degradations or [],
        "runtime": {
            "start_ts": now_ts(),
            "end_ts": None,
            "elapsed_s": None,
            "model_requests": None,
            "tools_used": [],
            "unfinished": [],
        },
    }
    if extra:
        for k, v in extra.items():
            result.setdefault(k, v)
    return result


def log_change(result: dict, step: str, note: str) -> None:
    """向 result.change_log 追加一条（ts/step/note）。"""
    result.setdefault("change_log", []).append({"ts": now_ts(), "step": step, "note": note})


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """Step 0：读取输入、分类、落盘 material_index / contract_meta / result.json。

    永不抛异常；任何失败都落盘一份合法结果。返回 result dict。
    """
    for d in (output_dir, work_dir):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass

    errors, degradations = [], []
    files, err = discover_input(input_dir)
    if err:
        degradations.append({"kind": "input_dir_missing", "detail": err})

    for f in files:
        f["kind"] = classify_file(f["rel_path"])

    case_type = infer_case_type(files)

    case_data, case_err = None, None
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        # 兼容 input.json 作 case 入口
        alt = os.path.join(input_dir, "input.json")
        if os.path.isfile(alt):
            case_path = alt
        else:
            case_path = ""
    if case_path:
        case_data, case_err = load_json_safe(case_path)
        if case_err:
            errors.append({"kind": "bad_case_json", "detail": case_err})

    case_id = extract_case_id(input_dir, case_data)
    output_contract = extract_output_contract(case_data)

    material_index = {
        "case_id": case_id,
        "case_type": case_type,
        "input_root": os.path.abspath(input_dir),
        "generated_ts": now_ts(),
        "files": files,
        "output_contract": output_contract,
        "terms_draft": [],
        "sources_draft": [],
        "evidence_draft": [],
        "conflicts": [],
        "gaps": [],
    }

    contract_meta = {
        "case_id": case_id,
        "case_type": case_type,
        "output_contract": output_contract,
        "required_products": [k for k, s in output_contract.items()
                              if isinstance(s, dict) and s.get("required", True)],
        "reserved_result_keys": sorted(RESERVED_RESULT_KEYS),
    }

    result = build_result_skeleton(case_id, output_contract, errors=errors,
                                   degradations=degradations)
    result["runtime"]["case_type"] = case_type

    # 空输入 / 坏 case.json 的诚实降级
    if not files:
        result["status"] = "insufficient_evidence"
        result["uncertainty"].append({
            "kind": "empty_input",
            "detail": "输入目录无任何材料，无法建设术语库；已按 insufficient_evidence 落盘。",
        })
    elif case_err:
        result["status"] = "input_error"
    log_change(result, "init", f"骨架落盘，case_type={case_type}，材料 {len(files)} 个文件。")

    try:
        write_json(material_index, os.path.join(work_dir, "material_index.json"))
        write_json(contract_meta, os.path.join(work_dir, "contract_meta.json"))
        write_json(result, os.path.join(output_dir, "result.json"))
    except OSError as e:
        errors.append({"kind": "write_failed", "detail": str(e)})
        result["status"] = "failed"

    return result


# ---------------------------------------------------------------------------
# 通用索引工具
# ---------------------------------------------------------------------------

def _read_draft(work_dir: str, name: str):
    """读 work 草稿；同时兼容 output 目录下已落盘的产物。"""
    cands = [os.path.join(work_dir, name)]
    return load_json_safe(cands[0])


def _as_list(data) -> list:
    if isinstance(data, dict):
        for key in ("terms", "sources", "evidence", "pending", "changes"):
            v = data.get(key)
            if isinstance(v, list):
                return v
        return []
    if isinstance(data, list):
        return data
    return []


def _id_map(items, key: str) -> dict:
    m = {}
    dup = []
    for it in items:
        if not isinstance(it, dict):
            continue
        v = it.get(key)
        if v is None:
            continue
        if v in m:
            dup.append(v)
        m[v] = it
    return m, dup


def _collect_issues():
    return {"errors": [], "warnings": []}


# ---------------------------------------------------------------------------
# 证据溯源校验
# ---------------------------------------------------------------------------

def validate_evidence(work_dir: str) -> dict:
    """校验：每条术语的证据 ID 可解析；每条证据有 locator + 非占位 quote；来源 ID 可解析。"""
    rep = {
        "check": "evidence",
        "ts": now_ts(),
        "errors": [],
        "warnings": [],
        "stats": {},
    }
    terms_data, te = _read_draft(work_dir, "terms.json")
    ev_data, ee = _read_draft(work_dir, "evidence.json")
    src_data, se = _read_draft(work_dir, "sources.json")

    terms = _as_list(terms_data)
    evidence = _as_list(ev_data)
    sources = _as_list(src_data)

    rep["stats"] = {"terms": len(terms), "evidence": len(evidence), "sources": len(sources)}

    ev_map, ev_dup = _id_map(evidence, "evidence_id")
    src_map, src_dup = _id_map(sources, "source_id")

    for d in ev_dup:
        rep["errors"].append({"kind": "duplicate_evidence_id", "id": d})
    for d in src_dup:
        rep["errors"].append({"kind": "duplicate_source_id", "id": d})

    # 证据字段校验
    for ev in evidence:
        eid = ev.get("evidence_id", "<none>")
        for f in EVIDENCE_REQUIRED:
            if ev.get(f) in (None, ""):
                rep["errors"].append({"kind": "evidence_missing_field", "id": eid, "field": f})
        q = ev.get("quote")
        if isinstance(q, str) and q.strip().lower() in QUOTE_PLACEHOLDERS:
            rep["errors"].append({
                "kind": "evidence_placeholder_quote", "id": eid,
                "detail": "quote 为占位符却未进入 uncertainty：取不到原文须显式标注并列入待补证。",
            })
        sid = ev.get("source_id")
        if sid and sid not in src_map:
            rep["errors"].append({"kind": "dangling_source_id", "id": eid, "source_id": sid})

    # 术语字段与证据关联校验
    seen_term_ids, term_dup = _id_map(terms, "term_id")
    for d in term_dup:
        rep["errors"].append({"kind": "duplicate_term_id", "id": d})
    for t in terms:
        tid = t.get("term_id", "<none>")
        for f in TERM_REQUIRED:
            if t.get(f) in (None, ""):
                rep["errors"].append({"kind": "term_missing_field", "id": tid, "field": f})
        eids = t.get("evidence_ids") or []
        if not isinstance(eids, list) or not eids:
            rep["errors"].append({"kind": "term_without_evidence", "id": tid})
        for eid in eids:
            if eid not in ev_map:
                rep["errors"].append({"kind": "dangling_evidence_id", "id": tid, "evidence_id": eid})

    # 来源字段校验
    for s in sources:
        sid = s.get("source_id", "<none>")
        for f in SOURCE_REQUIRED:
            if s.get(f) in (None, ""):
                rep["errors"].append({"kind": "source_missing_field", "id": sid, "field": f})
        if s.get("status") not in VALID_SOURCE_STATUS:
            rep["warnings"].append({"kind": "unknown_source_status", "id": sid,
                                    "status": s.get("status")})
        if s.get("read_scope") not in VALID_READ_SCOPE:
            rep["warnings"].append({"kind": "unknown_read_scope", "id": sid,
                                    "read_scope": s.get("read_scope")})

    # 反向：证据引用的 term_id 是否存在（仅警告，允许证据先于术语登记）
    for ev in evidence:
        for tid in (ev.get("term_ids") or []):
            if tid not in seen_term_ids:
                rep["warnings"].append({"kind": "evidence_orphan_term_ref", "id": ev.get("evidence_id"),
                                        "term_id": tid})

    rep["ok"] = not rep["errors"]
    return rep


# ---------------------------------------------------------------------------
# 一致性检查
# ---------------------------------------------------------------------------

def check_consistency(work_dir: str) -> dict:
    """三查：业务产物齐备、关联一致、缺项/冲突显式化。"""
    rep = {
        "check": "consistency",
        "ts": now_ts(),
        "errors": [],
        "warnings": [],
        "products": {},
        "gaps_found": [],
    }

    products = {
        "terms": "terms.json", "pending": "pending.json", "sources": "sources.json",
        "evidence": "evidence.json", "changes": "changes.json", "run_log": "run-log.json",
        "summary": "summary.md",
    }
    loaded = {}
    for k, fname in products.items():
        p = os.path.join(work_dir, fname)
        exists = os.path.isfile(p)
        rep["products"][k] = {"file": fname, "exists": exists}
        if not exists:
            rep["errors"].append({"kind": "missing_product", "product": k})
            continue
        if k == "summary":
            txt, err = read_text_safe(p)
            if err or not txt.strip():
                rep["errors"].append({"kind": "empty_summary", "product": k})
        else:
            obj, err = load_json_safe(p)
            if err:
                rep["errors"].append({"kind": "bad_json", "product": k, "detail": err})
                continue
            loaded[k] = obj

    terms = _as_list(loaded.get("terms"))
    pending = _as_list(loaded.get("pending"))
    evidence = _as_list(loaded.get("evidence"))
    sources = _as_list(loaded.get("sources"))
    changes = _as_list(loaded.get("changes"))
    run_log = loaded.get("run_log")

    term_map, _ = _id_map(terms, "term_id")
    ev_map, _ = _id_map(evidence, "evidence_id")
    src_map, _ = _id_map(sources, "source_id")

    # 待补证表：原因必填且不为空
    pending_map, pending_dup = _id_map(pending, "pending_id")
    for d in pending_dup:
        rep["errors"].append({"kind": "duplicate_pending_id", "id": d})
    for p in pending:
        pid = p.get("pending_id", "<none>")
        for f in PENDING_REQUIRED:
            if p.get(f) in (None, ""):
                rep["errors"].append({"kind": "pending_missing_field", "id": pid, "field": f})

    # 变更记录：merge/revise 必须有 before/after
    for c in changes:
        cid = c.get("change_id", "<none>")
        for f in CHANGE_REQUIRED:
            if c.get(f) in (None, ""):
                rep["errors"].append({"kind": "change_missing_field", "id": cid, "field": f})
        if c.get("step") in ("merge", "revise", "deprecate"):
            if "before" not in c or "after" not in c:
                rep["errors"].append({"kind": "change_missing_before_after", "id": cid})

    # 术语双向关联一致性（与 evidence 报告独立，这里只做交叉核对）
    for t in terms:
        tid = t.get("term_id")
        for eid in (t.get("evidence_ids") or []):
            if eid not in ev_map:
                rep["errors"].append({"kind": "dangling_evidence_id", "id": tid, "evidence_id": eid})
        st = t.get("status")
        if st and st not in VALID_TERM_STATUS:
            rep["warnings"].append({"kind": "unknown_term_status", "id": tid, "status": st})

    for ev in evidence:
        sid = ev.get("source_id")
        if sid and sid not in src_map:
            rep["errors"].append({"kind": "dangling_source_id", "id": ev.get("evidence_id"),
                                  "source_id": sid})

    # run-log 基本结构
    if isinstance(run_log, dict):
        for f in ("steps", "tools_used"):
            if f not in run_log:
                rep["warnings"].append({"kind": "run_log_missing_field", "field": f})
    else:
        rep["errors"].append({"kind": "bad_run_log", "detail": "run-log.json 须为对象"})

    # 缺项显式化：material_index 的 gaps/conflicts 必须被 uncertainty 覆盖的提示
    mi, mi_err = load_json_safe(os.path.join(work_dir, "material_index.json"))
    if not mi_err and isinstance(mi, dict):
        gaps = mi.get("gaps") or []
        conflicts = mi.get("conflicts") or []
        rep["gaps_found"] = [{"type": "gap", **g} if isinstance(g, dict) else g for g in gaps] + \
                            [{"type": "conflict", **c} if isinstance(c, dict) else c for c in conflicts]

    rep["ok"] = not rep["errors"]
    return rep


# ---------------------------------------------------------------------------
# 报告合并与状态提升
# ---------------------------------------------------------------------------

def _copy_drafts_to_output(work_dir: str, output_dir: str, contract: dict):
    """把 work 草稿复制到 output（产物名以契约 file 字段为准）。返回 (paths, errors)。"""
    paths, errors = {}, []
    for k, spec in contract.items():
        spec = spec if isinstance(spec, dict) else {}
        fname = spec.get("file", f"{k}.json")
        src = os.path.join(work_dir, fname)
        dst = os.path.join(output_dir, fname)
        if os.path.isfile(src):
            try:
                os.makedirs(output_dir, exist_ok=True)
                shutil.copyfile(src, dst)
                paths[k] = fname
            except OSError as e:
                errors.append({"kind": "copy_failed", "product": k, "detail": str(e)})
        else:
            paths[k] = None
    return paths, errors


def merge_reports(result_path: str, work_dir: str) -> dict:
    """Step 4：合并 evidence/check 报告，回填 sources/uncertainty/change_log，并提升状态。

    状态提升规则（诚实、不过度乐观）：
      - 存在 errors（脚本/IO/写盘失败）→ failed
      - 输入为空/无材料 → insufficient_evidence
      - 任一 required 产物缺失 → partial
      - evidence/check 有 errors（悬空、缺 quote、缺字段）→ partial
      - 否则 → complete
    """
    result, err = load_json_safe(result_path)
    if err or not isinstance(result, dict):
        return {"ok": False, "errors": [{"kind": "bad_result_json", "detail": err or "not a dict"}]}

    output_dir = os.path.dirname(os.path.abspath(result_path))
    contract = (result.get("deliverables") or {})
    # 从 contract_meta 恢复契约 spec
    meta, _ = load_json_safe(os.path.join(work_dir, "contract_meta.json"))
    oc = None
    if isinstance(meta, dict) and isinstance(meta.get("output_contract"), dict):
        oc = meta["output_contract"]
    if oc is None:
        oc = DEFAULT_OUTPUT_CONTRACT

    ev_rep, _ = load_json_safe(os.path.join(work_dir, "evidence_report.json"))
    chk_rep, _ = load_json_safe(os.path.join(work_dir, "check_report.json"))
    if not isinstance(ev_rep, dict):
        ev_rep = {}
    if not isinstance(chk_rep, dict):
        chk_rep = {}

    # 复制草稿
    paths, copy_errs = _copy_drafts_to_output(work_dir, output_dir, oc)
    for k, fname in paths.items():
        if k in result.get("deliverables", {}):
            result["deliverables"][k]["path"] = fname
            result["deliverables"][k]["produced"] = bool(fname)
            if fname and k in ("terms", "pending", "sources", "evidence", "changes"):
                obj, e = load_json_safe(os.path.join(output_dir, fname))
                result["deliverables"][k]["count"] = len(_as_list(obj)) if not e else None

    # 回填报告
    errs = list(ev_rep.get("errors") or []) + list(chk_rep.get("errors") or []) + copy_errs
    warns = list(ev_rep.get("warnings") or []) + list(chk_rep.get("warnings") or [])

    # sources 汇总：从 sources.json 抽关键字段
    src_obj, _ = load_json_safe(os.path.join(output_dir, "sources.json"))
    result["sources"] = []
    for s in _as_list(src_obj):
        if isinstance(s, dict):
            result["sources"].append({
                "source_id": s.get("source_id"),
                "title": s.get("title") or s.get("type"),
                "authors": s.get("authors"),
                "year": s.get("year"),
                "doi": s.get("doi"),
                "file": s.get("file_path"),
                "read_scope": s.get("read_scope"),
                "status": s.get("status"),
            })

    # uncertainty：证据占位、缺口、冲突
    unc = []
    for e in errs:
        if e.get("kind") in ("evidence_placeholder_quote", "term_without_evidence",
                             "dangling_evidence_id", "dangling_source_id"):
            unc.append(e)
    unc += [{"type": "gap", "detail": g} for g in (chk_rep.get("gaps_found") or [])]
    result["uncertainty"] = unc

    result["errors"] = errs
    result["degradations"] = (result.get("degradations") or []) + warns

    # 状态提升
    if result.get("errors"):
        # 已有 write_failed / bad_case_json 等致命错误才 failed；普通校验错是 partial
        fatal = any(e.get("kind") in ("write_failed", "copy_failed", "bad_case_json")
                    for e in result["errors"])
        result["status"] = "failed" if fatal else "partial"
    elif result.get("status") == "insufficient_evidence":
        pass
    else:
        missing = [k for k, s in result.get("deliverables", {}).items()
                   if s.get("required") and not s.get("produced")]
        if missing:
            result["status"] = "partial"
            result.setdefault("pending_human", []).append(
                {"kind": "missing_required_product", "products": missing,
                 "detail": "required 产物未产出，status=partial，请补齐后重跑 merge。"})
        elif ev_rep.get("errors") or chk_rep.get("errors"):
            result["status"] = "partial"
        else:
            result["status"] = "complete"

    result["runtime"]["end_ts"] = now_ts()
    log_change(result, "merge", f"合并报告：errors={len(errs)}，warnings={len(warns)}，status={result['status']}。")

    write_json(result, result_path)
    return result


# ---------------------------------------------------------------------------
# 最小夹具自检
# ---------------------------------------------------------------------------

def selfcheck() -> dict:
    """在临时目录跑 init→evidence→check→merge 全流程，断言关键不变量。"""
    report = {"ok": False, "checks": [], "detail": ""}
    tmp = tempfile.mkdtemp(prefix="termbase_selftest_")
    try:
        inp = os.path.join(tmp, "input")
        work = os.path.join(tmp, "work")
        out = os.path.join(tmp, "output")
        os.makedirs(os.path.join(inp, "source-cards"), exist_ok=True)

        # 夹具：case.json + 一张来源卡
        write_json({
            "id": "case-test-01",
            "domain": "porous_materials",
            "output_contract": DEFAULT_OUTPUT_CONTRACT,
        }, os.path.join(inp, "case.json"))
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 夹具任务\n")
        with open(os.path.join(inp, "source-cards", "src1-card.md"), "w", encoding="utf-8") as f:
            f.write("## 原文摘录\n吸附等温线 (adsorption isotherm) 表示……\n")

        r = bootstrap_result(inp, out, work)
        report["checks"].append(("init_status", r.get("status") in ("partial", "complete")))
        report["checks"].append(("material_index", os.path.isfile(os.path.join(work, "material_index.json"))))
        report["checks"].append(("result_json", os.path.isfile(os.path.join(out, "result.json"))))
        report["checks"].append(("case_id", r.get("case_id") == "case-test-01"))

        # 写合法草稿
        write_json({"sources": [{"source_id": "S1", "title": "来源卡", "authors": "测试",
                                 "year": "2026", "doi": "unknown", "file_path": "source-cards/src1-card.md",
                                 "read_scope": "excerpt", "status": "read"}]},
                   os.path.join(work, "sources.json"))
        write_json({"evidence": [{"evidence_id": "E1", "source_id": "S1",
                                  "locator": "source-cards/src1-card.md#L1",
                                  "quote": "吸附等温线 (adsorption isotherm)",
                                  "term_ids": ["T1"]}]},
                   os.path.join(work, "evidence.json"))
        write_json({"terms": [{"term_id": "T1", "zh": "吸附等温线", "en": "adsorption isotherm",
                               "sub_domain": "气体吸附", "definition": "……", "usage_boundary": "……",
                               "aliases": [], "evidence_ids": ["E1"], "status": "collected",
                               "review_status": "confirmed"}]},
                   os.path.join(work, "terms.json"))
        write_json({"pending": []}, os.path.join(work, "pending.json"))
        write_json({"changes": []}, os.path.join(work, "changes.json"))
        write_json({"steps": [], "tools_used": ["pdftotext"], "budget": {},
                    "unfinished": []}, os.path.join(work, "run-log.json"))
        with open(os.path.join(work, "summary.md"), "w", encoding="utf-8") as f:
            f.write("# 夹具总结\n")

        ev = validate_evidence(work)
        chk = check_consistency(work)
        write_json(ev, os.path.join(work, "evidence_report.json"))
        write_json(chk, os.path.join(work, "check_report.json"))
        merged = merge_reports(os.path.join(out, "result.json"), work)

        report["checks"].append(("evidence_ok", ev.get("ok") is True))
        report["checks"].append(("check_ok", chk.get("ok") is True))
        report["checks"].append(("merge_complete", merged.get("status") == "complete"))

        # 空输入 / 坏 JSON 降级
        r2 = bootstrap_result(os.path.join(tmp, "empty_input"), os.path.join(tmp, "out2"),
                              os.path.join(tmp, "work2"))
        report["checks"].append(("empty_input_degrade", r2.get("status") == "insufficient_evidence"))

        bad_inp = os.path.join(tmp, "bad_input")
        os.makedirs(bad_inp, exist_ok=True)
        with open(os.path.join(bad_inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")
        r3 = bootstrap_result(bad_inp, os.path.join(tmp, "out3"), os.path.join(tmp, "work3"))
        report["checks"].append(("bad_json_degrade", r3.get("status") == "input_error"))

        report["ok"] = all(ok for _, ok in report["checks"])
    except Exception as e:  # noqa: BLE001 —— 自检本身不能崩
        report["detail"] = f"selfcheck exception: {e!r}"
    finally:
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except OSError:
            pass
    return report
