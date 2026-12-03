# -*- coding: utf-8 -*-
"""skill_lib.py — 中英术语库建设 Skill 的共享实现（纯标准库）。

设计取向（与"学术论文写作"参考包不同的架构）：
  - 单一中间表示（working model / working.json）作为唯一事实源；
  - 阶段化流水线：discover -> normalize -> reconcile -> validate -> emit；
  - 术语稳定 ID 由规范化串哈希确定（可重跑、可插入、跨版本不漂移）；
  - 校验是"全图引用完整性"而非正文标记 grep：term <-> evidence <-> source
    <-> change <-> pending 五张表之间的悬空/重复/缺字段统一查。
本模块不生成科研内容；只做发现、规范化、去重提案、校验与落盘。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import unicodedata

SCHEMA_VERSION = "1.0.0"
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

# 单个输入文件大小上限（字节），超出跳过并记录，防止超大文件拖垮运行。
MAX_FILE_BYTES = 2 * 1024 * 1024

# 术语收录状态与评审状态枚举。
COLLECTION_STATUS = {"collected", "verified", "needs_revision", "proposed"}
REVIEW_STATUS = {"reviewed", "unreviewed", "disputed"}
READ_STATUS = {"read", "unread", "missing", "access_failed", "concept_mismatch"}
RUN_STATUS = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}

# 默认 output_contract：当 case.json 未显式给出时使用。
DEFAULT_OUTPUT_CONTRACT = {
    "terms": "terms.json",
    "pending": "pending.json",
    "sources": "sources.json",
    "evidence": "evidence.json",
    "changes": "changes.json",
    "run_log": "run-log.json",
    "summary": "summary.md",
}

# 术语表最低字段（validate 用）。
TERM_REQUIRED = {
    "term_id", "zh", "en", "subdomain", "definition", "usage_boundary",
    "aliases", "evidence_ids", "collection_status",
}
EVIDENCE_REQUIRED = {
    "evidence_id", "source_id", "locator", "quote", "quote_lang", "read_status",
    "term_ids",
}
SOURCE_REQUIRED = {"source_id", "title", "read_status"}
CHANGE_REQUIRED = {"change_id", "type", "before", "after", "justification"}
PENDING_REQUIRED = {"pending_id", "reason"}

_CHANGE_TYPES = {"merge", "revise", "add", "verify", "deprecate"}


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def norm_text(s):
    """文本规范化：Unicode 归一、去空白、全角转半角（用于稳定 ID 与去重比对）。"""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r"[\u00a0\u200b\u2007\u202f]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def norm_key(s):
    """更激进的比对键：小写、去标点、去空格，用于同义词形检测。"""
    s = norm_text(s).lower()
    s = re.sub(r"[\u4e00-\u9fff]", lambda m: m.group(0), s)
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s, flags=re.UNICODE)
    return s


def slug(s, maxlen=12):
    s = norm_key(s)
    return s[:maxlen] if s else "x"


def stable_term_id(zh, en, subdomain=""):
    """稳定 ID：由 (子方向|中文|英文) 的规范化串哈希得到，插入新词不改变旧 ID。"""
    base = "|".join([norm_text(subdomain), norm_text(zh), norm_text(en)])
    return "T-" + _md5(base)[:8]


def stable_id(prefix, *parts):
    return prefix + "-" + _md5("|".join(norm_text(p) for p in parts))[:8]


def load_json(path):
    """utf-8-sig 容错读取 JSON；返回 (obj, error)。坏文件不抛异常。"""
    if not os.path.exists(path):
        return None, "missing: %s" % path
    try:
        size = os.path.getsize(path)
        if size > MAX_FILE_BYTES:
            return None, "oversize(%dB): %s" % (size, path)
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except Exception as e:  # noqa: BLE001
        return None, "invalid_json(%s): %s" % (type(e).__name__, path)


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def iter_files(root, exts=None):
    """递归列出文件，跳过隐藏与超大文件；返回 (relpath, abspath) 列表。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            abspath = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(abspath) > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            if exts and os.path.splitext(fn)[1].lower() not in exts:
                continue
            rel = os.path.relpath(abspath, root).replace(os.sep, "/")
            out.append((rel, abspath))
    return out


def discover_input(input_dir):
    """扫描输入目录：识别 case.json、task.md 与材料文件，不假设固定文件名。"""
    report = {"case_json": None, "task_md": None, "materials": [],
              "warnings": []}
    for rel, abspath in iter_files(input_dir):
        base = os.path.basename(rel).lower()
        if base in ("case.json", "input.json"):
            report["case_json"] = rel
        elif base == "task.md":
            report["task_md"] = rel
        else:
            report["materials"].append({"path": rel, "abspath": abspath})
    if report["case_json"] is None:
        report["warnings"].append("no case.json/input.json found")
    return report


def detect_mode(input_dir):
    """按材料指纹判断 C01/C02/C03；不做硬编码，只给置信度。"""
    found = set()
    for rel, _abspath in iter_files(input_dir):
        found.add(os.path.basename(rel).lower())
    if "existing-library.json" in found and "existing-evidence.json" in found:
        return "C01"
    if "brief.json" in found and "change-requests.json" not in found:
        return "C02"
    if "change-requests.json" in found:
        return "C03"
    return "unknown"


def read_case_meta(input_dir):
    """读取 case.json 顶层元信息；失败时降级为文件名。"""
    report = discover_input(input_dir)
    case_id = None
    output_contract = None
    errors = []
    if report["case_json"]:
        obj, err = load_json(os.path.join(input_dir, report["case_json"]))
        if err:
            errors.append(err)
        elif isinstance(obj, dict):
            case_id = obj.get("id") or obj.get("case_id")
            oc = obj.get("output_contract")
            if isinstance(oc, dict):
                output_contract = oc
    if case_id is None:
        case_id = report["case_json"] or "unknown-case"
    if output_contract is None:
        output_contract = dict(DEFAULT_OUTPUT_CONTRACT)
    return case_id, output_contract, report, errors


def new_working_model(case_id, mode):
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "mode": mode,
        "created_at": now_iso(),
        "domain": "",
        "subdomain": "",
        "sources": [],
        "terms": [],
        "evidence": [],
        "pending": [],
        "changes": [],
        "change_log": [],
        "merge_proposals": [],
        "run_log": {
            "case_id": case_id,
            "mode": mode,
            "started_at": now_iso(),
            "input_summary": {},
            "steps": [],
            "tools_used": ["python3 scripts/skill_lib.py"],
            "unfinished": [],
            "execution_conditions": {"offline": True, "network": "disabled"},
        },
        "errors": [],
        "degradations": [],
        "uncertainty": [],
        "pending_human": [],
    }


def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：先落盘 partial 骨架（result.json + working.json + contract_meta）。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_id, output_contract, report, errors = read_case_meta(input_dir)
    mode = detect_mode(input_dir)
    wm = new_working_model(case_id, mode)
    wm["errors"].extend(errors)
    wm["run_log"]["input_summary"] = report
    wm["run_log"]["steps"].append(
        {"ts": now_iso(), "step": "init", "note": "skeleton created, status=partial"})
    if mode == "unknown":
        wm["degradations"].append("unable to infer C01/C02/C03 from material filenames")

    wm["change_log"].append(
        {"ts": now_iso(), "step": "init",
         "note": "partial skeleton; deliverables not yet produced"})

    contract_meta = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "mode": mode,
        "output_contract": output_contract,
        "required_deliverables": sorted(output_contract.values()),
    }
    save_json(os.path.join(work_dir, "working.json"), wm)
    save_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    result = {
        "case_id": case_id,
        "status": "partial",
        # output_contract 全字段：缺省 7 个交付物，值先置空。
        "terms": [],
        "pending": [],
        "sources": [],
        "evidence": [],
        "changes": [],
        "run_log": wm["run_log"],
        "summary": "",
        "deliverables": {k: None for k in output_contract},
        "uncertainty": [],
        "pending_human": [],
        "change_log": wm["change_log"],
        "errors": list(errors),
        "runtime": {"mode": mode, "schema_version": SCHEMA_VERSION},
    }
    save_json(os.path.join(output_dir, "result.json"), result)
    return result


def _ensure_list(wm, key):
    if not isinstance(wm.get(key), list):
        wm[key] = []
    return wm[key]


def log_step(wm, step, note):
    """向 change_log（ts/step/note 过程留痕）追加一条。"""
    _ensure_list(wm, "change_log").append(
        {"ts": now_iso(), "step": step, "note": note})


def normalize_model(wm):
    """填稳定 ID、规范化中英文、清理别名；不覆盖已存在的 term_id。"""
    seen_ids = set()
    report = {"filled_term_ids": 0, "normalized": 0, "warnings": []}
    for t in _ensure_list(wm, "terms"):
        if not isinstance(t, dict):
            report["warnings"].append("non-dict term dropped")
            continue
        zh = norm_text(t.get("zh", ""))
        en = norm_text(t.get("en", ""))
        t["zh"] = zh
        t["en"] = en
        report["normalized"] += 1
        if not t.get("term_id"):
            t["term_id"] = stable_term_id(zh, en, t.get("subdomain", ""))
            report["filled_term_ids"] += 1
        if t["term_id"] in seen_ids:
            report["warnings"].append("duplicate term_id: %s" % t["term_id"])
        seen_ids.add(t["term_id"])
        if not isinstance(t.get("aliases"), list):
            t["aliases"] = []
        if not isinstance(t.get("evidence_ids"), list):
            t["evidence_ids"] = []
        t.setdefault("review_status", "unreviewed")
    for e in _ensure_list(wm, "evidence"):
        if isinstance(e, dict):
            e.setdefault("quote_lang", "unknown")
            if not isinstance(e.get("term_ids"), list):
                e["term_ids"] = []
    for s in _ensure_list(wm, "sources"):
        if isinstance(s, dict) and not s.get("source_id"):
            s["source_id"] = stable_id("S", s.get("title", "untitled"))
    log_step(wm, "normalize",
             "filled_term_ids=%d, normalized=%d, warnings=%d" %
             (report["filled_term_ids"], report["normalized"], len(report["warnings"])))
    return report


def reconcile_model(wm):
    """去重提案：同规范化词形未合并即给出 merge proposal，绝不自动合并。"""
    norm_to_ids = {}
    proposals = []
    for t in _ensure_list(wm, "terms"):
        if not isinstance(t, dict):
            continue
        for field in ("zh", "en"):
            k = norm_key(t.get(field, ""))
            if not k:
                continue
            norm_to_ids.setdefault((field, k), []).append(t.get("term_id"))
    for (field, k), ids in norm_to_ids.items():
        if len(ids) > 1:
            proposals.append({
                "field": field,
                "norm_key": k,
                "term_ids": sorted(set(ids)),
                "suggestion": "合并重复词形或补证边界差异，并写入 changes.json",
            })
    wm["merge_proposals"] = proposals
    log_step(wm, "reconcile", "merge_proposals=%d" % len(proposals))
    return {"merge_proposals": len(proposals), "details": proposals}


def _find(items, key, val):
    for it in items:
        if it.get(key) == val:
            return it
    return None


def validate_model(wm, output_dir=None):
    """全图引用完整性校验，返回 (ok, report)。不修改内容。"""
    rep = {"ok": True, "errors": [], "warnings": []}

    def err(m):
        rep["ok"] = False
        rep["errors"].append(m)

    def warn(m):
        rep["warnings"].append(m)

    if not isinstance(wm, dict):
        return False, {"ok": False, "errors": ["working model is not an object"],
                       "warnings": []}
    if not wm.get("case_id"):
        err("missing case_id")
    terms = _ensure_list(wm, "terms")
    evidence = _ensure_list(wm, "evidence")
    sources = _ensure_list(wm, "sources")
    pending = _ensure_list(wm, "pending")
    changes = _ensure_list(wm, "changes")

    tids, eids, sids = set(), set(), set()
    for t in terms:
        missing = [f for f in TERM_REQUIRED if f not in t]
        if missing:
            err("term %s missing fields: %s" % (t.get("term_id", "?"), ",".join(missing)))
            continue
        tid = t["term_id"]
        if tid in tids:
            err("duplicate term_id: %s" % tid)
        tids.add(tid)
        if not t.get("evidence_ids"):
            warn("term %s has no evidence_ids" % tid)
        if t.get("collection_status") not in COLLECTION_STATUS:
            err("term %s bad collection_status: %r" % (tid, t.get("collection_status")))
    for e in evidence:
        missing = [f for f in EVIDENCE_REQUIRED if f not in e]
        if missing:
            err("evidence %s missing fields: %s" % (e.get("evidence_id", "?"), ",".join(missing)))
            continue
        eid = e["evidence_id"]
        if eid in eids:
            err("duplicate evidence_id: %s" % eid)
        eids.add(eid)
        if not str(e.get("quote", "")).strip():
            err("evidence %s has empty quote" % eid)
        if not str(e.get("locator", "")).strip():
            err("evidence %s has empty locator" % eid)
        if e.get("read_status") not in READ_STATUS:
            err("evidence %s bad read_status: %r" % (eid, e.get("read_status")))
    for s in sources:
        missing = [f for f in SOURCE_REQUIRED if f not in s]
        if missing:
            err("source %s missing fields: %s" % (s.get("source_id", "?"), ",".join(missing)))
            continue
        sid = s["source_id"]
        if sid in sids:
            err("duplicate source_id: %s" % sid)
        sids.add(sid)
        if s.get("read_status") not in READ_STATUS:
            err("source %s bad read_status: %r" % (sid, s.get("read_status")))
    for p in pending:
        missing = [f for f in PENDING_REQUIRED if f not in p]
        if missing:
            err("pending %s missing fields: %s" % (p.get("pending_id", "?"), ",".join(missing)))
        if not str(p.get("reason", "")).strip():
            err("pending %s has empty reason" % p.get("pending_id", "?"))
    for c in changes:
        missing = [f for f in CHANGE_REQUIRED if f not in c]
        if missing:
            err("change %s missing fields: %s" % (c.get("change_id", "?"), ",".join(missing)))
        if c.get("type") not in _CHANGE_TYPES:
            err("change %s bad type: %r" % (c.get("change_id", "?"), c.get("type")))

    # 跨表引用：term->evidence、evidence->source、evidence<->term、change->term。
    for t in terms:
        for eid in t.get("evidence_ids", []):
            if eid not in eids:
                err("term %s references missing evidence_id %s" % (t.get("term_id"), eid))
    for e in evidence:
        if e.get("source_id") not in sids:
            err("evidence %s references missing source_id %s" % (e.get("evidence_id"), e.get("source_id")))
        for tid in e.get("term_ids", []):
            if tid not in tids:
                err("evidence %s references missing term_id %s" % (e.get("evidence_id"), tid))
    for t in terms:
        # 反向检查：evidence.term_ids 应回指该 term。
        back = [e for e in evidence if t["term_id"] in e.get("term_ids", [])]
        if not back:
            warn("term %s is not back-referenced by any evidence.term_ids" % t["term_id"])
    for c in changes:
        tid = c.get("term_id")
        if tid is not None and tid not in tids:
            err("change %s references missing term_id %s" % (c.get("change_id"), tid))

    # 未定义来源但被使用 -> 已在 evidence 检查覆盖；输出目录合法性检查。
    if output_dir:
        result_path = os.path.join(output_dir, "result.json")
        r, err_ = load_json(result_path)
        if err_:
            warn("result.json not loadable yet: %s" % err_)
        elif isinstance(r, dict) and r.get("status") == "complete":
            # 已声明 complete 时必须无 error。
            if not rep["ok"]:
                rep["errors"].append("result.json declares complete but validation has errors")
                rep["ok"] = False
    rep["stats"] = {"terms": len(terms), "evidence": len(evidence),
                    "sources": len(sources), "pending": len(pending),
                    "changes": len(changes)}
    return rep["ok"], rep


def emit_model(wm, output_dir, work_dir=None):
    """由 working model 落盘 7 个交付物 + result.json，并回填校验报告。"""
    os.makedirs(output_dir, exist_ok=True)
    if work_dir:
        os.makedirs(work_dir, exist_ok=True)
    case_id = wm.get("case_id", "unknown-case")

    terms_obj = {
        "schema_version": SCHEMA_VERSION, "case_id": case_id,
        "domain": wm.get("domain", ""), "subdomain": wm.get("subdomain", ""),
        "terms": _ensure_list(wm, "terms"),
    }
    pending_obj = {"schema_version": SCHEMA_VERSION, "case_id": case_id,
                   "pending": _ensure_list(wm, "pending")}
    sources_obj = {"schema_version": SCHEMA_VERSION, "case_id": case_id,
                   "sources": _ensure_list(wm, "sources")}
    evidence_obj = {"schema_version": SCHEMA_VERSION, "case_id": case_id,
                    "evidence": _ensure_list(wm, "evidence")}
    changes_obj = {"schema_version": SCHEMA_VERSION, "case_id": case_id,
                   "base_version": wm.get("base_version", "v0"),
                   "changes": _ensure_list(wm, "changes")}
    run_log = dict(wm.get("run_log", {}))
    run_log["finished_at"] = now_iso()
    wm["run_log"] = run_log

    save_json(os.path.join(output_dir, "terms.json"), terms_obj)
    save_json(os.path.join(output_dir, "pending.json"), pending_obj)
    save_json(os.path.join(output_dir, "sources.json"), sources_obj)
    save_json(os.path.join(output_dir, "evidence.json"), evidence_obj)
    save_json(os.path.join(output_dir, "changes.json"), changes_obj)
    save_json(os.path.join(output_dir, "run-log.json"), run_log)
    summary_md = render_summary(wm, run_log)
    with open(os.path.join(output_dir, "summary.md"), "w", encoding="utf-8") as f:
        f.write(summary_md)

    ok, rep = validate_model(wm, output_dir=output_dir)
    status = "complete" if ok else "partial"
    wm["change_log"] = _ensure_list(wm, "change_log")
    wm["change_log"].append(
        {"ts": now_iso(), "step": "emit",
         "note": "deliverables written; status=%s, validation_errors=%d" %
                 (status, len(rep["errors"]))})
    result = {
        "case_id": case_id,
        "status": status,
        # output_contract 全字段：直接内嵌内容，便于评审逐条回查。
        "terms": _ensure_list(wm, "terms"),
        "pending": _ensure_list(wm, "pending"),
        "sources": _ensure_list(wm, "sources"),
        "evidence": _ensure_list(wm, "evidence"),
        "changes": _ensure_list(wm, "changes"),
        "run_log": run_log,
        "summary": summary_md,
        "deliverables": {
            "terms": "terms.json", "pending": "pending.json", "sources": "sources.json",
            "evidence": "evidence.json", "changes": "changes.json",
            "run_log": "run-log.json", "summary": "summary.md",
        },
        "uncertainty": _ensure_list(wm, "uncertainty"),
        "pending_human": _ensure_list(wm, "pending_human"),
        "change_log": wm["change_log"],
        "errors": rep["errors"],
        "degradations": _ensure_list(wm, "degradations"),
        "validation": rep,
        "runtime": {"mode": wm.get("mode"), "schema_version": SCHEMA_VERSION},
    }
    save_json(os.path.join(output_dir, "result.json"), result)
    if work_dir:
        save_json(os.path.join(work_dir, "validation_report.json"), rep)
        save_json(os.path.join(work_dir, "working.json"), wm)
    return result


def render_summary(wm, run_log=None):
    run_log = run_log or wm.get("run_log", {})
    lines = [
        "# 术语库建设运行摘要",
        "",
        "- case_id: %s" % wm.get("case_id"),
        "- mode: %s" % wm.get("mode"),
        "- domain: %s" % (wm.get("domain") or "(未声明)"),
        "- subdomain: %s" % (wm.get("subdomain") or "(未声明)"),
        "- 收录条目数: %d" % len(_ensure_list(wm, "terms")),
        "- 待补证条目数: %d" % len(_ensure_list(wm, "pending")),
        "- 证据条数: %d" % len(_ensure_list(wm, "evidence")),
        "- 来源条数: %d" % len(_ensure_list(wm, "sources")),
        "",
        "## 术语表",
        "",
    ]
    for t in _ensure_list(wm, "terms"):
        lines.append("- `%s` %s / %s（%s，状态=%s）" % (
            t.get("term_id", "?"), t.get("zh", ""), t.get("en", ""),
            t.get("subdomain", ""), t.get("collection_status", "")))
    lines += ["", "## 待补证", ""]
    for p in _ensure_list(wm, "pending"):
        lines.append("- `%s` %s：%s" % (p.get("pending_id", "?"),
                                       p.get("candidate_zh") or p.get("candidate_en", ""),
                                       p.get("reason", "")))
    lines += ["", "## 变更", ""]
    for c in _ensure_list(wm, "changes"):
        lines.append("- `%s` %s：%s -> %s（%s）" % (
            c.get("change_id", "?"), c.get("type", ""),
            c.get("before", ""), c.get("after", ""), c.get("justification", "")))
    lines += ["", "## 未完成 / 待人工", ""]
    for u in _ensure_list(wm, "unfinished") + _ensure_list(wm, "pending_human"):
        lines.append("- %s" % u)
    if run_log.get("unfinished"):
        lines += ["", "## run_log.unfinished", ""]
        for u in run_log["unfinished"]:
            lines.append("- %s" % u)
    return "\n".join(lines) + "\n"


def selfcheck():
    """最小夹具自检：init -> 填充 -> emit -> validate 全链路，空/坏输入不崩溃。"""
    import tempfile
    base = tempfile.mkdtemp(prefix="skill-selfcheck-")
    indir = os.path.join(base, "input")
    outdir = os.path.join(base, "output")
    workdir = os.path.join(base, "work")
    os.makedirs(indir, exist_ok=True)
    os.makedirs(os.path.join(indir, "source-cards"), exist_ok=True)
    with open(os.path.join(indir, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"id": "SELF", "output_contract": dict(DEFAULT_OUTPUT_CONTRACT)}, f)
    with open(os.path.join(indir, "brief.json"), "w", encoding="utf-8") as f:
        json.dump({"domain": "test"}, f)
    with open(os.path.join(indir, "source-cards", "S01.md"), "w", encoding="utf-8") as f:
        f.write("## S01\n\n孔隙率 porosity\n")

    r = bootstrap_result(indir, outdir, workdir)
    assert r["status"] == "partial", r
    wm, _ = load_json(os.path.join(workdir, "working.json"))
    wm["terms"].append({
        "term_id": None, "zh": "孔隙率", "en": "porosity", "subdomain": "孔结构表征",
        "definition": "材料中孔体积占总体积的比例。", "usage_boundary": "不用于描述孔径分布。",
        "aliases": ["孔隙度"], "evidence_ids": ["E1"], "collection_status": "collected",
    })
    wm["evidence"].append({
        "evidence_id": "E1", "source_id": "S1", "locator": "source-cards/S01.md#p1",
        "quote": "孔隙率 porosity", "quote_lang": "zh", "read_status": "read",
        "term_ids": [],
    })
    wm["sources"].append({
        "source_id": "S1", "title": "测试来源", "read_status": "read",
    })
    normalize_model(wm)
    for t in wm["terms"]:
        t["evidence_ids"] = [e["evidence_id"] for e in wm["evidence"]]
    for e in wm["evidence"]:
        e["term_ids"] = [t["term_id"] for t in wm["terms"]]
    reconcile_model(wm)
    result = emit_model(wm, outdir, workdir)
    assert result["status"] == "complete", result
    assert os.path.exists(os.path.join(outdir, "terms.json"))
    assert os.path.exists(os.path.join(outdir, "pending.json"))
    assert os.path.exists(os.path.join(outdir, "result.json"))

    # 空目录：insufficient_evidence，不抛异常。
    empty = os.path.join(base, "empty")
    os.makedirs(empty, exist_ok=True)
    r2 = bootstrap_result(empty, os.path.join(empty, "out"), os.path.join(empty, "work"))
    assert r2["status"] == "partial"

    # 坏 JSON：input_error 骨架，不崩溃。
    bad = os.path.join(base, "bad")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ not valid json ")
    r3 = bootstrap_result(bad, os.path.join(bad, "out"), os.path.join(bad, "work"))
    assert r3["status"] == "partial"
    assert r3["errors"], r3
    return {"ok": True, "tmp": base}
