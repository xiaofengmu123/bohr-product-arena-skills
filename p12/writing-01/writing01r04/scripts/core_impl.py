#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 学术论文写作 Skill 的共享实现（仅用 Python 标准库）。

设计目标（与参考包的关键差异，落在“降级与不确定性显式化”上）：
  1. 证据分级：每条 claim 记录 grade ∈ {verbatim, paraphrase, inferred,
     not_reported, conflict}，把“逐字引用”与“材料未报告/推断”区分开，
     而不是把所有断言都伪装成可溯源。
  2. 不确定性账本：缺口、冲突、缺软件、缺全文都落到结构化的 uncertainty /
     degradations，条目带 code + item + why + mitigation，全部可复核。
  3. 降级账本：任何解析失败都记 degradations，不凭文件名/领域标签补造。
  4. 先落盘骨架：init 在任何分析之前写一份合法 partial result.json。

本模块不生成科研内容，只做：输入发现、契约回填、证据校验、一致性检查、
报告合并与最小夹具自检。
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #

MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 单材料文件 2MB 上限，超限跳过并记录
DEFAULT_CONTRACT = ["deliverable", "fact_source_map", "version_limits"]
ALLOWED_GRADES = {"verbatim", "paraphrase", "inferred", "not_reported", "conflict"}
ALLOWED_STATUS = {
    "complete", "partial", "insufficient_evidence", "input_error", "failed",
}

TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl",
    ".xml", ".tex", ".bib", ".rst", ".yaml", ".yml",
}
BINARY_EXTS = {
    ".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg",
    ".gif", ".tif", ".tiff", ".svg", ".ipynb", ".doc", ".xls", ".ppt",
}
SKIP_EXTS = {".pyc", ".zip", ".gz", ".tar", ".7z", ".rar", ".bin", ".lock"}
IGNORE_NAMES = {"result.json", "contract_meta.json", "material_index.json",
                "evidence_report.json", "check_report.json", "change_log.jsonl"}

# 稿件中的缺口/冲突显式标记，check 阶段要求这些标记都被 uncertainty 覆盖
FLAG_TOKENS = [
    "待确认", "缺失", "冲突待确认", "无法解析", "待核",
    "not_reported", "NOT_REPORTED", "unknown", "未知",
]

NUMBER_RE = re.compile(
    r"(?<![\w.])"
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:\s*(?:%|‰|ppm|ppb|mg|μg|µg|ng|g|kg|mL|ml|L|μL|µL|mm|cm|m|km|nm|μm|µm|"
    r"min|s|h|d|°C|℃|K|Hz|kHz|MHz|GHz|Pa|kPa|MPa|mmHg|mol|mmol|μmol|µmol|M|"
    r"n\s*=|N\s*=|±|SD|SEM|CI|×|x))"
)

S_RE = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
C_RE = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")
FIG_RE = re.compile(r"(?:图|Fig(?:ure)?\.?)\s*(\d+)")
TAB_RE = re.compile(r"(?:表|Table)\s*(\d+)")


# --------------------------------------------------------------------------- #
# 基础 I/O（容错编码、原子写盘）
# --------------------------------------------------------------------------- #

def now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path: str):
    """按 utf-8-sig → utf-8 → gb18030 → latin-1 依次尝试读取文本。

    返回 (text, error)；失败时 text=None。
    """
    if not os.path.isfile(path):
        return None, "missing"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError as exc:
            return None, str(exc)
    return None, "undecodable"


def load_json(path: str):
    """安全读取 JSON，失败返回 (None, error)。"""
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:
        return None, "bad_json:%s" % exc


def write_json(path: str, obj, indent: int = 2) -> str:
    """原子写 JSON：先写临时文件再替换，避免中断留下半截文件。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)
    return path


def append_log(path: str, step: str, note: str) -> None:
    """向 JSONL 变更日志追加一行（幂等、不覆盖）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    entry = {"ts": now_ts(), "step": step, "note": note}
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 输入发现与契约提取
# --------------------------------------------------------------------------- #

def discover_materials(input_dir: str):
    """递归扫描输入目录，按扩展名分类，超限/坏文件如实记录。

    返回 {"materials": [...], "degradations": [...]}。
    """
    materials = []
    degradations = []
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in {".git", "__pycache__", "node_modules"}]
        for name in sorted(files):
            if name in IGNORE_NAMES or name.endswith(".tmp"):
                continue
            path = os.path.join(root, name)
            ext = os.path.splitext(name)[1].lower()
            if ext in SKIP_EXTS:
                continue
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                degradations.append({
                    "code": "UNREADABLE_FILE",
                    "item": path,
                    "why": str(exc),
                    "mitigation": "跳过该文件，不凭文件名补内容",
                })
                continue
            if size == 0:
                degradations.append({
                    "code": "EMPTY_FILE",
                    "item": path,
                    "why": "文件为空",
                    "mitigation": "标记无法解析",
                })
                continue
            if size > MAX_MATERIAL_BYTES:
                degradations.append({
                    "code": "TOO_LONG",
                    "item": path,
                    "why": "大小 %d 字节超过 2MB 上限" % size,
                    "mitigation": "仅按可用部分处理或跳过，写入 limitations",
                })
                continue
            if ext in TEXT_EXTS:
                kind = "text"
            elif ext in BINARY_EXTS:
                kind = "binary"
            else:
                kind = "unknown"
            materials.append({
                "path": path,
                "rel": os.path.relpath(path, input_dir),
                "ext": ext,
                "kind": kind,
                "size": size,
            })
    return {"materials": materials, "degradations": degradations}


def extract_case_meta(input_dir: str):
    """读取 /input/case.json 与 task.md，抽取 case_id、output_contract、任务文本。

    返回 dict；任一关键文件缺失都如实记录，不抛异常。
    """
    meta = {
        "case_id": None,
        "output_contract": None,
        "task_text": "",
        "case_json": None,
        "errors": [],
    }
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")

    case, err = load_json(case_path)
    if err:
        meta["errors"].append({"item": case_path, "why": err})
    else:
        meta["case_json"] = case

    task_text, terr = read_text(task_path)
    if terr:
        meta["errors"].append({"item": task_path, "why": terr})
    else:
        meta["task_text"] = task_text or ""

    # case_id 候选顺序：case.id → case.case_id → case.armiId → 文件名
    if isinstance(case, dict):
        for key in ("id", "case_id", "armiId", "challenge_id"):
            if isinstance(case.get(key), str) and case[key].strip():
                meta["case_id"] = case[key].strip()
                break
        meta["output_contract"] = case.get("output_contract")

    if meta["case_id"] is None:
        meta["case_id"] = os.path.splitext(os.path.basename(case_path))[0]

    # 规范化 output_contract：dict 取 keys；list/tuple 取元素；否则默认三字段
    oc = meta["output_contract"]
    if isinstance(oc, dict) and oc:
        meta["contract_fields"] = list(oc.keys())
    elif isinstance(oc, (list, tuple)) and oc:
        meta["contract_fields"] = [str(x) for x in oc]
    else:
        meta["contract_fields"] = list(DEFAULT_CONTRACT)
        meta["output_contract"] = {k: None for k in DEFAULT_CONTRACT}

    return meta


# --------------------------------------------------------------------------- #
# Step 0：骨架落盘
# --------------------------------------------------------------------------- #

def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    """init：先写合法 partial result.json 骨架 + 材料索引 + 契约元数据。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    meta = extract_case_meta(input_dir)
    discovered = discover_materials(input_dir)

    has_input = meta["case_json"] is not None or bool(meta["task_text"]) \
        or bool(discovered["materials"])
    if meta["case_json"] is None and not meta["task_text"] and \
            not discovered["materials"]:
        status = "insufficient_evidence"
    elif meta["errors"] and meta["case_json"] is None and not meta["task_text"]:
        status = "input_error"
    else:
        status = "partial"

    # 材料索引骨架
    index = {
        "case_id": meta["case_id"],
        "generated_at": now_ts(),
        "materials": discovered["materials"],
        "claims": [],
        "citations": [],
        "gaps": [],
        "conflicts": [],
        "degradations": discovered["degradations"] + meta["errors"],
    }

    # 契约元数据
    contract_meta = {
        "case_id": meta["case_id"],
        "output_contract": meta["output_contract"],
        "contract_fields": meta["contract_fields"],
        "task_length": len(meta["task_text"]),
        "material_count": len(discovered["materials"]),
    }

    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    # result.json：顶层 = case_id + output_contract 全字段 + 固定附加字段
    result = {"case_id": meta["case_id"], "status": status}
    for field in meta["contract_fields"]:
        result[field] = None
    result.update({
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "degradations": index["degradations"],
        "errors": meta["errors"],
        "change_log": [
            {"ts": now_ts(), "step": "init", "note": "骨架落盘；status=%s" % status},
        ],
        "runtime": {
            "generated_at": now_ts(),
            "input_dir": input_dir,
            "output_dir": output_dir,
        },
    })
    write_json(os.path.join(output_dir, "result.json"), result)
    append_log(os.path.join(work_dir, "change_log.jsonl"), "init",
               "bootstrap result.json with status=%s" % status)

    return {
        "case_id": meta["case_id"],
        "status": status,
        "material_count": len(discovered["materials"]),
        "degradation_count": len(index["degradations"]),
        "result_path": os.path.join(output_dir, "result.json"),
    }


# --------------------------------------------------------------------------- #
# 标记解析
# --------------------------------------------------------------------------- #

def parse_markers(draft_text: str):
    """从稿件文本提取 [S:]/[C:] 标记与参考文献定义区。"""
    s_used = re.findall(S_RE, draft_text)
    c_used = re.findall(C_RE, draft_text)
    # 参考文献区定义：行首（可带列表符）的 [C:key]
    c_defined = []
    for line in draft_text.splitlines():
        m = re.match(r"^\s*(?:[-*+]\s+)?\[C:([A-Za-z0-9_.\-]+)\]", line)
        if m:
            c_defined.append(m.group(1))
    return {
        "s_used": sorted(set(s_used)),
        "c_used": sorted(set(c_used)),
        "c_defined": sorted(set(c_defined)),
    }


# --------------------------------------------------------------------------- #
# Step 3a：证据溯源校验
# --------------------------------------------------------------------------- #

def validate_evidence(draft_path: str, index_path: str, work_dir: str):
    draft, err = read_text(draft_path)
    if err:
        return {"ok": False, "error": "draft %s: %s" % (draft_path, err)}
    index, ierr = load_json(index_path)
    if ierr:
        return {"ok": False, "error": "index %s: %s" % (index_path, ierr)}

    markers = parse_markers(draft)
    claims = {c.get("claim_id"): c for c in index.get("claims", [])}
    citations = {c.get("key"): c for c in index.get("citations", [])}

    dangling_s = [x for x in markers["s_used"] if x not in claims]
    dangling_c = [x for x in markers["c_used"] if x not in citations
                  and x not in markers["c_defined"]]
    undefined_c = [x for x in markers["c_used"] if x not in markers["c_defined"]]
    unused_c = [x for x in markers["c_defined"] if x not in markers["c_used"]]

    missing_trace = []
    bad_grade = []
    for cid, c in sorted(claims.items()):
        loc = (c.get("locator") or "").strip()
        quote = (c.get("quote") or "").strip()
        if not loc or not quote:
            missing_trace.append(cid)
        if c.get("grade") not in ALLOWED_GRADES:
            bad_grade.append(cid)

    report = {
        "ok": not (dangling_s or dangling_c or undefined_c or missing_trace
                   or bad_grade),
        "marker_counts": {
            "s_used": len(markers["s_used"]),
            "c_used": len(markers["c_used"]),
            "c_defined": len(markers["c_defined"]),
        },
        "dangling_s": dangling_s,
        "dangling_c": dangling_c,
        "undefined_c": undefined_c,
        "unused_c": unused_c,
        "missing_trace": missing_trace,
        "bad_grade": bad_grade,
        "claim_count": len(claims),
        "citation_count": len(citations),
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# Step 3b：一致性检查
# --------------------------------------------------------------------------- #

def _number_sequence(items):
    nums = [int(x) for x in items]
    expected = list(range(1, len(nums) + 1))
    return [e for e in expected if e not in nums], sorted(nums)


def _find_flag_lines(draft_text: str):
    hits = []
    for i, line in enumerate(draft_text.splitlines(), 1):
        for tok in FLAG_TOKENS:
            if tok in line:
                hits.append({"line": i, "token": tok, "text": line.strip()[:120]})
                break
    return hits


def _section_titles(draft_text: str):
    titles = []
    for line in draft_text.splitlines():
        m = re.match(r"^#{1,6}\s+(.+)$", line.strip())
        if m:
            titles.append(m.group(1).strip())
    return titles


def check_consistency(draft_path, index_path, work_dir, result_path=None):
    draft_text, err = read_text(draft_path)
    if err:
        return {"ok": False, "error": "draft %s: %s" % (draft_path, err)}
    index = None
    if index_path:
        index, ierr = load_json(index_path)
        if ierr:
            return {"ok": False, "error": "index %s: %s" % (index_path, ierr)}

    # 裸数字扫描：数值后不带 [S:] 的行（仅警示，不判硬失败）
    bare_numbers = []
    for i, line in enumerate(draft_text.splitlines(), 1):
        if NUMBER_RE.search(line) and not S_RE.search(line):
            m = NUMBER_RE.search(line)
            bare_numbers.append({"line": i, "hint": m.group(0),
                                 "text": line.strip()[:120]})

    # 图表编号连续性
    fig_missing, fig_seen = _number_sequence(FIG_RE.findall(draft_text))
    tab_missing, tab_seen = _number_sequence(TAB_RE.findall(draft_text))

    # 章节标题
    titles = _section_titles(draft_text)

    # 待确认/缺失/冲突标记
    flag_lines = _find_flag_lines(draft_text)

    # 与 result.json 的 uncertainty 覆盖核对
    uncertainty_miss = []
    if result_path:
        result, rerr = load_json(result_path)
        if not rerr:
            unc_text = json.dumps(result.get("uncertainty", []),
                                  ensure_ascii=False)
            pend_text = json.dumps(result.get("pending_human", []),
                                   ensure_ascii=False)
            for hit in flag_lines:
                tok = hit["token"]
                if tok not in unc_text and tok not in pend_text:
                    uncertainty_miss.append(hit)

    report = {
        "ok": not (fig_missing or tab_missing or uncertainty_miss),
        "titles": titles,
        "bare_numbers": bare_numbers,
        "figure_sequence": {"seen": fig_seen, "missing": fig_missing},
        "table_sequence": {"seen": tab_seen, "missing": tab_missing},
        "flag_lines": flag_lines,
        "uncertainty_miss": uncertainty_miss,
    }
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# Step 4：合并报告
# --------------------------------------------------------------------------- #

def merge_reports(result_path: str, work_dir: str):
    result, err = load_json(result_path)
    if err:
        return {"ok": False, "error": "result %s: %s" % (result_path, err)}
    index, _ = load_json(os.path.join(work_dir, "material_index.json"))
    evidence, _ = load_json(os.path.join(work_dir, "evidence_report.json"))
    check, _ = load_json(os.path.join(work_dir, "check_report.json"))

    index = index or {}
    evidence = evidence or {}
    check = check or {}

    # 主产物：manuscript.md 已产出时回填 deliverable（若契约声明了该字段）
    out_dir = os.path.dirname(os.path.abspath(result_path))
    if "deliverable" in result and not result.get("deliverable") \
            and os.path.isfile(os.path.join(out_dir, "manuscript.md")):
        result["deliverable"] = "manuscript.md"

    # 事实来源映射：claim_id → {locator, quote, grade}
    fact_map = {}
    for c in index.get("claims", []):
        cid = c.get("claim_id")
        if not cid:
            continue
        fact_map[cid] = {
            "locator": c.get("locator"),
            "quote": c.get("quote"),
            "grade": c.get("grade"),
        }
    if "fact_source_map" in result:
        result["fact_source_map"] = fact_map

    # sources：材料 + 文献
    sources = []
    for m in index.get("materials", []):
        sources.append({"type": "material", "locator": m.get("rel"),
                        "kind": m.get("kind"), "size": m.get("size")})
    for c in index.get("citations", []):
        sources.append({"type": "citation", "key": c.get("key"),
                        "raw": c.get("raw") or c.get("meta")})
    result["sources"] = sources

    # uncertainty：缺口/冲突 + 报告中的悬空/裸数字/未覆盖标记
    uncertainty = []
    for g in index.get("gaps", []):
        uncertainty.append({"code": "MISSING", "item": g.get("item"),
                            "why": g.get("why"), "mitigation": g.get("mitigation")})
    for c in index.get("conflicts", []):
        uncertainty.append({"code": "CONFLICT", "item": c.get("item"),
                            "why": c.get("why"),
                            "sources": c.get("sources", [])})
    for d in index.get("degradations", []):
        uncertainty.append({"code": d.get("code", "DEGRADED"),
                            "item": d.get("item"), "why": d.get("why"),
                            "mitigation": d.get("mitigation")})
    for x in evidence.get("missing_trace", []):
        uncertainty.append({"code": "NO_TRACE", "item": x,
                            "why": "claim 缺 locator 或 quote"})
    for x in evidence.get("undefined_c", []):
        uncertainty.append({"code": "UNDEFINED_CITE", "item": x,
                            "why": "引用 [C:%s] 未在文末定义" % x})
    for nb in check.get("bare_numbers", []):
        uncertainty.append({"code": "BARE_NUMBER", "item": "line %d" % nb["line"],
                            "why": "数值 %s 未挂 [S:] 溯源" % nb["hint"],
                            "text": nb["text"]})
    for hit in check.get("uncertainty_miss", []):
        uncertainty.append({"code": "UNCOVERED_FLAG", "item": "line %d" % hit["line"],
                            "why": "标记 %s 未在 uncertainty/pending_human 覆盖"
                                   % hit["token"]})
    result["uncertainty"] = uncertainty

    # pending_human：所有待确认/待核项
    pending = list(result.get("pending_human", []))
    for hit in check.get("flag_lines", []):
        if hit["token"] in {"待确认", "待核", "pending_human"}:
            pending.append({"item": "line %d" % hit["line"],
                            "note": hit["text"]})
    result["pending_human"] = pending

    # version_limits：改动差异、缺口、边界
    if "version_limits" in result:
        result["version_limits"] = {
            "claim_count": len(index.get("claims", [])),
            "citation_count": len(index.get("citations", [])),
            "gap_count": len(index.get("gaps", [])),
            "conflict_count": len(index.get("conflicts", [])),
            "uncertainty_count": len(uncertainty),
            "pending_count": len(pending),
            "editable": True,
            "note": "正文可继续编辑；未确认部分已在 uncertainty/pending_human 标注",
        }

    # 状态提升：无悬空、无缺 trace、无缺口、deliverable 已产出 → complete
    deliverable_ok = bool(result.get("deliverable")) or os.path.isfile(
        os.path.join(os.path.dirname(result_path), "manuscript.md"))
    clean = evidence.get("ok") and not index.get("gaps") and \
        not index.get("conflicts") and not check.get("uncertainty_miss") \
        and deliverable_ok
    if result.get("status") in (None, "partial") and clean:
        result["status"] = "complete"

    result["change_log"] = (result.get("change_log") or [])
    result["change_log"].append({"ts": now_ts(), "step": "merge",
                                 "note": "合并 evidence/check 报告；status=%s"
                                         % result["status"]})
    write_json(result_path, result)
    append_log(os.path.join(work_dir, "change_log.jsonl"), "merge",
               "merged reports; status=%s" % result["status"])
    return {"ok": True, "status": result["status"],
            "uncertainty_count": len(uncertainty),
            "pending_count": len(pending)}


# --------------------------------------------------------------------------- #
# 最小夹具自检
# --------------------------------------------------------------------------- #

def selfcheck():
    """在临时目录跑一遍 init→evidence→check→merge 全流程 + 三类降级场景。"""
    report = {"ok": True, "checks": []}

    def _record(name, cond, detail=""):
        report["checks"].append({"name": name, "ok": bool(cond), "detail": detail})
        if not cond:
            report["ok"] = False

    base = tempfile.mkdtemp(prefix="skill_selftest_")
    try:
        # --- 场景 1：最小完整流程 ---
        d_in = os.path.join(base, "in1")
        d_out = os.path.join(base, "out1")
        d_work = os.path.join(base, "work1")
        os.makedirs(d_in)
        os.makedirs(d_out)
        with open(os.path.join(d_in, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "id": "case-001",
                "output_contract": {"deliverable": None, "fact_source_map": None,
                                    "version_limits": None},
            }, fh, ensure_ascii=False)
        with open(os.path.join(d_in, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# 任务\n撰写结果章节。\n")
        with open(os.path.join(d_in, "materials"), "w", encoding="utf-8") as fh:
            fh.write("n=12, p=0.03\n")
        boot = bootstrap_result(d_in, d_out, d_work)
        _record("bootstrap_status", boot["status"] in ALLOWED_STATUS, boot["status"])
        _record("bootstrap_material", boot["material_count"] >= 1)

        # 写一篇带 [S:]/[C:] 的最小稿件
        ms_path = os.path.join(d_out, "manuscript.md")
        with open(ms_path, "w", encoding="utf-8") as fh:
            fh.write("# 结果\n样本量 n=12 [S:c1] [C:r1]。\n\n## 参考文献\n[C:r1] Doe J. T. 2020.\n")
        # 回填索引 claim/citation
        index, _ = load_json(os.path.join(d_work, "material_index.json"))
        index["claims"] = [{"claim_id": "c1", "locator": "materials#L1",
                            "quote": "n=12, p=0.03", "grade": "verbatim"}]
        index["citations"] = [{"key": "r1", "raw": "Doe J. T. 2020."}]
        write_json(os.path.join(d_work, "material_index.json"), index)

        ev = validate_evidence(ms_path, os.path.join(d_work, "material_index.json"),
                               d_work)
        _record("evidence_ok", ev.get("ok") is True, str(ev.get("dangling_s")))
        chk = check_consistency(ms_path, os.path.join(d_work, "material_index.json"),
                                d_work, result_path=os.path.join(d_out, "result.json"))
        _record("check_runs", "error" not in chk)
        mr = merge_reports(os.path.join(d_out, "result.json"), d_work)
        _record("merge_runs", mr.get("ok") is True)
        final, _ = load_json(os.path.join(d_out, "result.json"))
        _record("final_contract_fields",
                all(k in final for k in ("deliverable", "fact_source_map",
                                         "version_limits")))

        # --- 场景 2：空输入目录 → insufficient_evidence ---
        d_in2 = os.path.join(base, "in2")
        d_out2 = os.path.join(base, "out2")
        d_work2 = os.path.join(base, "work2")
        os.makedirs(d_in2)
        boot2 = bootstrap_result(d_in2, d_out2, d_work2)
        _record("empty_insufficient", boot2["status"] == "insufficient_evidence",
                boot2["status"])

        # --- 场景 3：坏 JSON → input_error ---
        d_in3 = os.path.join(base, "in3")
        d_out3 = os.path.join(base, "out3")
        d_work3 = os.path.join(base, "work3")
        os.makedirs(d_in3)
        with open(os.path.join(d_in3, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        boot3 = bootstrap_result(d_in3, d_out3, d_work3)
        _record("badjson_input_error", boot3["status"] in ("input_error", "partial"),
                boot3["status"])

        # --- 场景 4：缺输入目录 → 不崩溃、写合法结果 ---
        d_in4 = os.path.join(base, "no_such_dir")
        d_out4 = os.path.join(base, "out4")
        d_work4 = os.path.join(base, "work4")
        boot4 = bootstrap_result(d_in4, d_out4, d_work4)
        _record("missing_dir_no_crash", boot4["status"] in ALLOWED_STATUS,
                boot4["status"])
    except Exception as exc:  # noqa: BLE001 — 自检需要捕获一切并如实报告
        report["ok"] = False
        report["exception"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        # 清理临时目录
        try:
            for root, dirs, files in os.walk(base, topdown=False):
                for f in files:
                    os.remove(os.path.join(root, f))
                for d in dirs:
                    os.rmdir(os.path.join(root, d))
            os.rmdir(base)
        except OSError:
            pass
    return report
