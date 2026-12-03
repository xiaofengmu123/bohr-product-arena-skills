#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 学术论文写作 Skill 的共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。功能：
  1) 输入发现与解析（case.json / task.md / 材料扫描，utf-8-sig 容错）
  2) result.json 骨架落盘（output_contract 全字段 + 固定附加字段）
  3) 证据溯源校验（[S:]/[C:] 双向映射 + locator + 逐字 quote 真伪核对）
  4) 一致性检查（章节/图表/引用/状态标记/声明字段）
  5) 报告合并与状态诚实提升
  6) 最小夹具自检（正常流程 + 空输入 + 坏 JSON）

本模块不生成科研内容，只落盘骨架、校验证据、检查一致性并合并报告。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import tempfile

SCHEMA_VERSION = "1.0.0"
MAX_MATERIAL_SIZE = 2_000_000  # 2MB，超限标记但不崩溃

FIXED_RESULT_FIELDS = [
    "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "runtime",
]
DEFAULT_CONTRACT_FIELDS = ["deliverable", "fact_source_map", "version_limits"]
LIST_DEFAULT_FIELDS = {"fact_source_map", "sources", "uncertainty", "pending_human",
                       "change_log", "errors", "degradations"}
DICT_DEFAULT_FIELDS = {"version_limits", "runtime"}

STATUS_VALUES = {
    "complete", "partial", "insufficient_evidence", "input_error", "failed",
}

CLAIM_KINDS = {
    "numeric", "unit", "sample_size", "statistic", "figure_caption",
    "table_caption", "citation", "term", "method", "conclusion", "other",
}

STATUS_MARKERS = [
    "[缺失]", "[待确认]", "[冲突待确认]", "[无法解析]", "[待核]", "[无法核实]",
]

MATERIAL_EXT = {
    ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".tsv",
    ".txt", ".md", ".tex", ".png", ".jpg", ".jpeg", ".svg", ".json", ".xml",
    ".html", ".htm", ".rtf", ".odt", ".bib", ".ris",
}
EXCLUDE_BASENAMES = {
    "case.json", "task.md", "result.json", "github_url.txt", "submission.zip",
}

S_ID_RE = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
C_ID_RE = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")
HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$", flags=re.M)
FIG_NUM_RE = re.compile(r"(?:图|Figure|Fig\.?)\s*(\d+)")
TAB_NUM_RE = re.compile(r"(?:表|Table)\s*(\d+)")

DECLARATION_KEYS = {
    "conflict_of_interest": ["利益冲突", "conflict of interest", "competing interests"],
    "data_availability": ["数据可得", "数据可用", "data availability", "data and code availability"],
    "author_contributions": ["作者贡献", "author contributions", "contribution statement"],
}


def now_ts() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path):
    """读取 UTF-8 文本，先 utf-8-sig（去 BOM），失败返回 None。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return fh.read()
    except Exception:
        return None


def read_json(path, default=None):
    """读取 JSON，返回 (value, error)。error 为 None 表示成功。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh), None
    except FileNotFoundError:
        return default, "file_not_found"
    except Exception as exc:  # noqa: BLE001
        return default, f"parse_error: {exc}"


def write_json(path, obj):
    """原子化写 JSON（先写 .tmp 再替换）。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def write_text(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


# --------------------------------------------------------------------------- #
# 输入发现与解析
# --------------------------------------------------------------------------- #

def discover_materials(input_dir):
    """扫描输入目录，返回材料记录列表（不含 case.json/task.md）。"""
    materials = []
    if not os.path.isdir(input_dir):
        return materials
    for root, _dirs, files in os.walk(input_dir):
        for f in sorted(files):
            if f.lower() in EXCLUDE_BASENAMES:
                continue
            full = os.path.join(root, f)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            ext = os.path.splitext(f)[1].lower()
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            materials.append({
                "src_path": rel,
                "ext": ext,
                "size": size,
                "is_material": ext in MATERIAL_EXT,
                "skipped": size > MAX_MATERIAL_SIZE,
            })
    return materials


def _locator_scheme(ext):
    if ext in {".pdf", ".png", ".jpg", ".jpeg", ".svg", ".pptx", ".ppt", ".docx", ".doc", ".rtf", ".odt"}:
        return "page"
    if ext in {".csv", ".tsv", ".xlsx", ".xls"}:
        return "row"
    return "para"


def load_case(input_dir):
    """读取 case.json 与 task.md，返回规范化的 case 信息。"""
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    case, case_err = read_json(case_path, None)
    task_text = read_text(task_path) or ""

    case_id = None
    output_contract = None
    contract_fields = []
    if isinstance(case, dict):
        case_id = case.get("id") or case.get("case_id")
        output_contract = case.get("output_contract")
        if isinstance(output_contract, dict):
            contract_fields = [k for k in output_contract.keys() if isinstance(k, str)]
        elif isinstance(output_contract, list):
            contract_fields = [x for x in output_contract if isinstance(x, str)]

    if not case_id:
        base = os.path.basename(case_path)
        case_id = os.path.splitext(base)[0] if base else "unknown"
    if not case_id or case_id in {"case", "case.json"}:
        case_id = "unknown"
    if not contract_fields:
        contract_fields = list(DEFAULT_CONTRACT_FIELDS)

    case_exists = os.path.isfile(case_path)
    task_exists = os.path.isfile(task_path)
    bad_json = case_exists and case_err is not None

    return {
        "case_id": case_id,
        "case": case if isinstance(case, dict) else {},
        "task_text": task_text,
        "output_contract": output_contract,
        "contract_fields": contract_fields,
        "case_exists": case_exists,
        "task_exists": task_exists,
        "bad_json": bad_json,
        "case_err": case_err,
    }


# --------------------------------------------------------------------------- #
# Step 0：骨架落盘
# --------------------------------------------------------------------------- #

def bootstrap_material_index(input_dir, work_dir, case):
    materials = discover_materials(input_dir)
    records = []
    for i, m in enumerate(materials, 1):
        mid = "M%02d" % i
        records.append({
            "material_id": mid,
            "src_path": m["src_path"],
            "ext": m["ext"],
            "size": m["size"],
            "parse_status": "pending",
            "parse_note": "",
            "extracted_path": f"extracted/{mid}.txt",
            "locator_scheme": _locator_scheme(m["ext"]),
            "is_material": m["is_material"],
            "skipped": m["skipped"],
        })
    index = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case["case_id"],
        "generated_ts": now_ts(),
        "materials": records,
        "claims": [],
        "statements": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "pending_human": [],
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case["case_id"],
        "output_contract": case["output_contract"],
        "contract_fields": case["contract_fields"],
        "schema_version": SCHEMA_VERSION,
        "generated_ts": now_ts(),
    })
    return index


def bootstrap_result(input_dir, output_dir, work_dir):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case = load_case(input_dir)
    index = bootstrap_material_index(input_dir, work_dir, case)

    result = {"case_id": case["case_id"]}
    for f in case["contract_fields"]:
        if f in LIST_DEFAULT_FIELDS:
            result[f] = []
        elif f in DICT_DEFAULT_FIELDS:
            result[f] = {}
        else:
            result[f] = None

    result["status"] = "partial"
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = [{
        "ts": now_ts(),
        "step": "init",
        "note": "落盘 partial 结果骨架与材料索引（output_contract 全字段已回填占位值）",
    }]
    result["errors"] = []
    result["degradations"] = []
    result["runtime"] = {
        "started_ts": now_ts(),
        "schema_version": SCHEMA_VERSION,
        "material_count": len(index["materials"]),
    }

    if case["bad_json"]:
        result["status"] = "input_error"
        result["errors"].append(f"case.json 无法解析: {case['case_err']}")
    elif not case["case_exists"] and not case["task_exists"] and not index["materials"]:
        result["status"] = "insufficient_evidence"
        result["errors"].append("输入目录为空或缺少 case.json / task.md / 材料")

    write_json(os.path.join(output_dir, "result.json"), result)
    return result


# --------------------------------------------------------------------------- #
# Step 3：证据溯源校验
# --------------------------------------------------------------------------- #

def normalize_ws(s):
    return re.sub(r"\s+", "", s or "")


def verify_quote(quote, material_text):
    """核对 quote 是否为材料的逐字子串（归一化空白后比对）。"""
    q = (quote or "").strip()
    nq = normalize_ws(q)
    if len(nq) < 8:
        return {"status": "too_short", "note": "quote 归一化后长度不足 8 字符，无法可靠核对"}
    if not material_text or not material_text.strip():
        return {"status": "unverified", "note": "材料抽取文本缺失，无法核对（请先落盘 extracted/<material_id>.txt）"}
    nm = normalize_ws(material_text)
    if nq in nm:
        return {"status": "confirmed", "note": "quote 逐字命中材料抽取文本"}
    if nq.lower() in nm.lower():
        return {"status": "confirmed_fuzzy", "note": "quote 忽略大小写后命中，建议复核大小写"}
    return {"status": "not_found", "note": "quote 在材料抽取文本中未命中，需复核是否逐字取自原文"}


def load_material_texts(work_dir, materials):
    texts = {}
    for m in materials:
        mid = m.get("material_id")
        if not mid:
            continue
        p = m.get("extracted_path") or f"extracted/{mid}.txt"
        if not os.path.isabs(p):
            p = os.path.join(work_dir, p)
        txt = read_text(p)
        if txt:
            texts[mid] = txt
    return texts


def validate_evidence(draft_path, index_path, work_dir):
    draft = read_text(draft_path) or ""
    index, _err = read_json(index_path, None)
    if not isinstance(index, dict):
        index = {}

    statements = [s for s in index.get("statements", []) if isinstance(s, dict)]
    claims = [c for c in index.get("claims", []) if isinstance(c, dict)]
    citations = [c for c in index.get("citations", []) if isinstance(c, dict)]
    materials = [m for m in index.get("materials", []) if isinstance(m, dict)]

    stmt_by_id = {s.get("statement_id"): s for s in statements if s.get("statement_id")}
    claim_by_id = {c.get("claim_id"): c for c in claims if c.get("claim_id")}
    cit_by_key = {c.get("ref_key"): c for c in citations if c.get("ref_key")}
    mat_texts = load_material_texts(work_dir, materials)

    draft_s = set(S_ID_RE.findall(draft))
    draft_c = set(C_ID_RE.findall(draft))

    report = {
        "draft_statements": sorted(draft_s),
        "draft_citations": sorted(draft_c),
        "dangling_statements": [],
        "dangling_citations": [],
        "orphan_statements": [],
        "untraced_statements": [],
        "missing_claim": [],
        "missing_locator": [],
        "missing_quote": [],
        "quote_issues": [],
        "backlink_missing": [],
        "orphan_claims": [],
        "defined_unused_citations": [],
        "citation_backlink_missing": [],
        "fatal_issues": [],
        "ok": True,
    }

    for s in sorted(draft_s):
        if s not in stmt_by_id:
            report["dangling_statements"].append(s)
    for c in sorted(draft_c):
        if c not in cit_by_key:
            report["dangling_citations"].append(c)

    for sid in sorted(stmt_by_id):
        if sid not in draft_s:
            report["orphan_statements"].append(sid)

    for sid in sorted(stmt_by_id):
        if sid not in draft_s:
            continue
        st = stmt_by_id[sid]
        sclaims = st.get("claims") or []
        if not sclaims:
            report["untraced_statements"].append(sid)
            continue
        for cid in sclaims:
            c = claim_by_id.get(cid)
            if c is None:
                report["missing_claim"].append({"statement_id": sid, "claim_id": cid})
                continue
            loc = c.get("locator") if isinstance(c.get("locator"), dict) else {}
            if not (loc.get("material_id") and loc.get("location")):
                report["missing_locator"].append(cid)
            if not (c.get("quote") and str(c["quote"]).strip()):
                report["missing_quote"].append(cid)
            if sid not in (c.get("used_by") or []):
                report["backlink_missing"].append({"claim_id": cid, "statement_id": sid})

    for cid, c in claim_by_id.items():
        q = c.get("quote")
        if not q or not str(q).strip():
            continue
        loc = c.get("locator") if isinstance(c.get("locator"), dict) else {}
        mid = loc.get("material_id")
        verdict = verify_quote(str(q), mat_texts.get(mid))
        c["quote_verification"] = verdict
        if verdict["status"] in ("not_found", "too_short", "unverified", "confirmed_fuzzy"):
            report["quote_issues"].append({"claim_id": cid, **verdict})

    for cid in sorted(claim_by_id):
        if not claim_by_id[cid].get("used_by"):
            report["orphan_claims"].append(cid)

    for key, c in cit_by_key.items():
        supports = c.get("supporting_statements") or []
        if not supports:
            report["defined_unused_citations"].append(key)
        for sid in supports:
            if sid not in stmt_by_id:
                report["citation_backlink_missing"].append({"ref_key": key, "statement_id": sid})

    draft_stmt_ids = [s for s in stmt_by_id if s in draft_s]
    untraced_set = set(report["untraced_statements"])
    traced_count = sum(1 for s in draft_stmt_ids if s not in untraced_set)
    report["trace_completeness"] = (
        round(traced_count / len(draft_stmt_ids), 4) if draft_stmt_ids else None
    )
    total_quotes = sum(1 for c in claims if c.get("quote") and str(c["quote"]).strip())
    confirmed = sum(
        1 for c in claims
        if c.get("quote_verification", {}).get("status") in ("confirmed", "confirmed_fuzzy")
    )
    report["quote_confirmed_ratio"] = round(confirmed / total_quotes, 4) if total_quotes else None

    # 致命问题（阻止 complete）
    if report["dangling_statements"]:
        report["fatal_issues"].append("dangling_statements")
    if report["dangling_citations"]:
        report["fatal_issues"].append("dangling_citations")
    if report["untraced_statements"]:
        report["fatal_issues"].append("untraced_statements")
    if report["missing_claim"]:
        report["fatal_issues"].append("missing_claim")
    if report["missing_locator"]:
        report["fatal_issues"].append("missing_locator")
    if report["missing_quote"]:
        report["fatal_issues"].append("missing_quote")
    if any(i["status"] == "not_found" for i in report["quote_issues"]):
        report["fatal_issues"].append("quote_not_found")
    report["ok"] = not report["fatal_issues"]

    # 把核对结果回写进索引（增量改进）
    if claim_by_id:
        write_json(index_path, index)
    os.makedirs(os.path.join(work_dir, "reports"), exist_ok=True)
    write_json(os.path.join(work_dir, "reports", "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# Step 3：一致性检查
# --------------------------------------------------------------------------- #

def has_gap(nums):
    if not nums:
        return False
    uniq = sorted(set(nums))
    return uniq != list(range(1, len(uniq) + 1))


def check_consistency(draft_path, index_path, work_dir, result_path=None):
    draft = read_text(draft_path) or ""
    index, _err = read_json(index_path, None)
    if not isinstance(index, dict):
        index = {}
    claims = [c for c in index.get("claims", []) if isinstance(c, dict)]
    citations = [c for c in index.get("citations", []) if isinstance(c, dict)]
    statements = [s for s in index.get("statements", []) if isinstance(s, dict)]
    claim_ids = {c.get("claim_id") for c in claims if c.get("claim_id")}
    ref_keys = {c.get("ref_key") for c in citations if c.get("ref_key")}
    stmt_ids = {s.get("statement_id") for s in statements if s.get("statement_id")}

    report = {
        "headings": [],
        "figures": [],
        "tables": [],
        "figure_gap": False,
        "table_gap": False,
        "markers_found": [],
        "uncovered_markers": [],
        "sources_ok": True,
        "sources_issues": [],
        "result_valid": None,
        "result_issues": [],
        "declarations": {},
        "fatal": False,
    }

    report["headings"] = [h.strip() for h in HEADING_RE.findall(draft)]
    fig_nums = [int(x) for x in FIG_NUM_RE.findall(draft)]
    tab_nums = [int(x) for x in TAB_NUM_RE.findall(draft)]
    report["figures"] = sorted(set(fig_nums))
    report["tables"] = sorted(set(tab_nums))
    report["figure_gap"] = has_gap(fig_nums)
    report["table_gap"] = has_gap(tab_nums)

    report["markers_found"] = [mk for mk in STATUS_MARKERS if mk in draft]

    dl = draft.lower()
    for key, needles in DECLARATION_KEYS.items():
        report["declarations"][key] = any(n in dl for n in needles)

    if result_path:
        res, res_err = read_json(result_path, None)
        if res is None or not isinstance(res, dict):
            report["result_valid"] = False
            report["result_issues"].append(f"result.json 缺失或非法: {res_err}")
        else:
            report["result_valid"] = True
            for src in res.get("sources", []):
                if not isinstance(src, dict):
                    continue
                cid = src.get("claim_id")
                rid = src.get("ref_id")
                if cid and cid not in claim_ids and (not rid):
                    report["sources_issues"].append({"entry": src, "issue": "claim_id 不在索引"})
                elif rid and rid not in ref_keys and (not cid):
                    report["sources_issues"].append({"entry": src, "issue": "ref_id 不在索引"})
                elif not cid and not rid:
                    report["sources_issues"].append({"entry": src, "issue": "缺少 claim_id/ref_id"})
            report["sources_ok"] = not report["sources_issues"]
            unc_text = json.dumps(res.get("uncertainty", []), ensure_ascii=False)
            for mk in report["markers_found"]:
                label = mk.strip("[]")
                if label not in unc_text:
                    report["uncovered_markers"].append(mk)
            for f in FIXED_RESULT_FIELDS:
                if f not in res:
                    report["result_issues"].append(f"缺少固定字段 {f}")

    # 致命结构问题
    if report["figure_gap"] or report["table_gap"]:
        report["fatal"] = True
    if report["result_valid"] is False:
        report["fatal"] = True
    if report["sources_issues"]:
        report["fatal"] = True

    os.makedirs(os.path.join(work_dir, "reports"), exist_ok=True)
    write_json(os.path.join(work_dir, "reports", "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# Step 4：合并报告
# --------------------------------------------------------------------------- #

def build_fact_source_map(index):
    out = []
    for c in index.get("claims", []):
        if not isinstance(c, dict):
            continue
        out.append({
            "claim_id": c.get("claim_id"),
            "statement_ids": c.get("used_by") or [],
            "kind": c.get("kind"),
            "locator": c.get("locator"),
            "quote": c.get("quote"),
            "quote_verification": c.get("quote_verification", {}).get("status"),
            "status": c.get("status"),
        })
    return out


def merge_reports(result_path, index_path, work_dir):
    res, res_err = read_json(result_path, None)
    if not isinstance(res, dict):
        res = {"case_id": "unknown", "status": "failed"}
        if res_err:
            res.setdefault("errors", []).append(f"result.json 读取失败: {res_err}")
    index, _err = read_json(index_path, None)
    if not isinstance(index, dict):
        index = {}
    ev, _ = read_json(os.path.join(work_dir, "reports", "evidence_report.json"), None)
    chk, _ = read_json(os.path.join(work_dir, "reports", "check_report.json"), None)
    ev = ev if isinstance(ev, dict) else {}
    chk = chk if isinstance(chk, dict) else {}

    # sources：claims + citations
    sources = []
    for c in index.get("claims", []):
        if not isinstance(c, dict):
            continue
        sources.append({
            "claim_id": c.get("claim_id"),
            "kind": c.get("kind"),
            "locator": c.get("locator"),
            "quote": c.get("quote"),
            "quote_verification": c.get("quote_verification", {}).get("status"),
            "status": c.get("status"),
        })
    for c in index.get("citations", []):
        if not isinstance(c, dict):
            continue
        sources.append({
            "ref_id": c.get("ref_key"),
            "author": c.get("author"),
            "year": c.get("year"),
            "journal": c.get("journal"),
            "volume": c.get("volume"),
            "pages": c.get("pages"),
            "doi": c.get("doi"),
            "supporting_statements": c.get("supporting_statements"),
        })
    res["sources"] = sources

    # uncertainty：汇总非致命告警 + 状态标记 + 冲突/缺口
    unc = []
    seen = set()

    def add_unc(entry):
        key = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            unc.append(entry)

    for it in ev.get("quote_issues", []):
        if it.get("status") in ("unverified", "too_short", "confirmed_fuzzy"):
            add_unc({"type": "quote_unverified", "claim_id": it.get("claim_id"), "note": it.get("note")})
    for o in ev.get("orphan_claims", []):
        add_unc({"type": "orphan_claim", "claim_id": o, "note": "已定义但未被任何 statement 使用"})
    for o in ev.get("orphan_statements", []):
        add_unc({"type": "orphan_statement", "statement_id": o, "note": "索引定义但稿件未使用"})
    for o in ev.get("defined_unused_citations", []):
        add_unc({"type": "defined_unused_citation", "ref_key": o, "note": "文末定义但正文未引用"})
    for b in ev.get("backlink_missing", []):
        add_unc({"type": "backlink_missing", **b, "note": "claim.used_by 缺少反向链接"})
    for b in ev.get("citation_backlink_missing", []):
        add_unc({"type": "citation_backlink_missing", **b, "note": "引用条目支撑了不存在的 statement"})
    for mk in chk.get("markers_found", []):
        add_unc({"type": "status_marker", "marker": mk, "note": "稿件含待核标记，需人工复核"})
    for cf in index.get("conflicts", []):
        if isinstance(cf, dict):
            add_unc({"type": "conflict", **cf})
        else:
            add_unc({"type": "conflict", "note": str(cf)})
    for gp in index.get("gaps", []):
        if isinstance(gp, dict):
            add_unc({"type": "gap", **gp})
        else:
            add_unc({"type": "gap", "note": str(gp)})
    res["uncertainty"] = unc
    res["pending_human"] = index.get("pending_human") or res.get("pending_human") or []

    # 契约字段回填
    if "fact_source_map" in res and not res.get("fact_source_map"):
        res["fact_source_map"] = build_fact_source_map(index)
    if "version_limits" in res and not res.get("version_limits"):
        res["version_limits"] = {
            "edited": True,
            "pending_human": res.get("pending_human", []),
            "limitations": [i.get("note") for i in unc if i.get("note")],
        }

    # 状态提升（诚实）
    output_dir = os.path.dirname(result_path) or "."
    artifacts = [f for f in os.listdir(output_dir) if f != "result.json"] if os.path.isdir(output_dir) else []
    deliverable_done = bool(res.get("deliverable")) or "manuscript.md" in artifacts or bool(artifacts)
    ev_fatal = bool(ev.get("fatal_issues"))
    chk_fatal = bool(chk.get("fatal"))

    if res.get("status") not in ("insufficient_evidence", "input_error", "failed"):
        if ev_fatal or chk_fatal:
            res["status"] = "partial"
        elif deliverable_done and ev.get("ok") and chk.get("result_valid") is not False:
            res["status"] = "complete"
        else:
            res["status"] = "partial"

    res["change_log"] = list(res.get("change_log") or [])
    res["change_log"].append({
        "ts": now_ts(),
        "step": "merge",
        "note": "合并 evidence/check 报告：回填 sources/uncertainty/pending_human，状态=" + str(res["status"]),
    })
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res.setdefault("runtime", {})["finished_ts"] = now_ts()

    write_json(result_path, res)
    return {"status": res["status"], "sources": len(sources), "uncertainty": len(unc)}


# --------------------------------------------------------------------------- #
# 自检（最小夹具）
# --------------------------------------------------------------------------- #

def selfcheck():
    """在临时目录跑一遍完整流程：init → 注入材料/索引 → evidence/check/merge，
    并验证空输入与坏 JSON 两种降级场景。返回 {"ok": bool, "checks": [...]}。"""
    checks = []
    root = tempfile.mkdtemp(prefix="facttrace_selftest_")
    try:
        # 场景 1：正常流程
        inp = os.path.join(root, "in1")
        out = os.path.join(root, "out1")
        work = os.path.join(root, "work1")
        os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
        write_json(os.path.join(inp, "case.json"), {
            "id": "case-selftest-001",
            "output_contract": {
                "deliverable": "manuscript.md",
                "fact_source_map": [],
                "version_limits": {},
            },
        })
        write_text(os.path.join(inp, "task.md"), "# 自检测试任务\n")
        material_text = "The sample size was n=42 and the mean difference was 3.5 (SD 0.4)."
        write_text(os.path.join(inp, "materials", "data.txt"), material_text)

        bootstrap_result(inp, out, work)
        index, _ = read_json(os.path.join(work, "material_index.json"), None)
        mid = index["materials"][0]["material_id"]
        write_text(os.path.join(work, "extracted", f"{mid}.txt"), material_text)

        index["claims"] = [{
            "claim_id": "C1",
            "kind": "sample_size",
            "statement": "纳入分析的样本量为 42 例",
            "locator": {"material_id": mid, "location": "p1 ¶1"},
            "quote": "The sample size was n=42",
            "quote_status": "verbatim",
            "confidence": "high",
            "status": "confirmed",
            "used_by": ["S1"],
        }]
        index["statements"] = [{
            "statement_id": "S1",
            "text": "纳入分析的样本量为 42 例",
            "claims": ["C1"],
            "section": "results",
        }]
        index["citations"] = []
        write_json(os.path.join(work, "material_index.json"), index)
        write_text(os.path.join(out, "manuscript.md"),
                   "# 结果\n\n纳入分析的样本量为 42 例 [S:S1]。\n\n## 参考文献\n\n")

        ev = validate_evidence(os.path.join(out, "manuscript.md"),
                               os.path.join(work, "material_index.json"), work)
        chk = check_consistency(os.path.join(out, "manuscript.md"),
                                os.path.join(work, "material_index.json"), work,
                                result_path=os.path.join(out, "result.json"))
        merged = merge_reports(os.path.join(out, "result.json"),
                               os.path.join(work, "material_index.json"), work)
        res, _ = read_json(os.path.join(out, "result.json"), None)
        checks.append({
            "case": "normal_flow",
            "pass": bool(
                ev.get("ok") and ev.get("quote_confirmed_ratio") == 1.0
                and res.get("status") == "complete"
                and res.get("case_id") == "case-selftest-001"
                and res.get("sources") and "change_log" in res
            ),
            "detail": {"status": merged.get("status"), "evidence_ok": ev.get("ok"),
                       "quote_ratio": ev.get("quote_confirmed_ratio")},
        })

        # 场景 2：空输入
        inp2 = os.path.join(root, "empty")
        out2 = os.path.join(root, "out2")
        work2 = os.path.join(root, "work2")
        os.makedirs(inp2, exist_ok=True)
        bootstrap_result(inp2, out2, work2)
        res2, _ = read_json(os.path.join(out2, "result.json"), None)
        checks.append({
            "case": "empty_input",
            "pass": bool(res2 and res2.get("status") == "insufficient_evidence"),
            "detail": {"status": (res2 or {}).get("status")},
        })

        # 场景 3：坏 JSON
        inp3 = os.path.join(root, "badjson")
        out3 = os.path.join(root, "out3")
        work3 = os.path.join(root, "work3")
        os.makedirs(inp3, exist_ok=True)
        write_text(os.path.join(inp3, "case.json"), "{ this is not json")
        bootstrap_result(inp3, out3, work3)
        res3, _ = read_json(os.path.join(out3, "result.json"), None)
        checks.append({
            "case": "bad_json",
            "pass": bool(res3 and res3.get("status") == "input_error"),
            "detail": {"status": (res3 or {}).get("status")},
        })

        ok = all(c["pass"] for c in checks)
        return {"ok": ok, "checks": checks}
    finally:
        shutil.rmtree(root, ignore_errors=True)
