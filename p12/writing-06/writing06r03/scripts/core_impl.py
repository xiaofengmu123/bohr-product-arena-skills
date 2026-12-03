#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 去冗余防御性表达 Skill 的共享实现（纯标准库）。

设计目标：确定性（同一输入、同一参数下两次运行产物一致）+ 边界保护 + 可复核。

本模块只负责：输入发现、材料索引、候选扫描、证据/一致性校验、报告合并与自检。
不生成科研内容；正文修改由模型在 SKILL.md 流程约束下完成，本模块负责"可验证"。

约定（详见 references/conventions.md）：
  - 材料文本以"相对 input 目录"的路径入索引，产物内不写绝对路径；
  - 所有 ID 由内容哈希生成（stable_id），排序与遍历顺序固定；
  - change_log.ts 取材料内时间戳或 RUNTIME_TS，缺省为 "0"（不用墙钟）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- constants
MAX_FILE_BYTES = 2 * 1024 * 1024          # 单材料大小上限，超限跳过并记录
SNIPPET_CHARS = 400                        # 材料预览长度（写入索引，供模型快速读）
STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")

# 评分维度 → 产物映射（供 SKILL.md / checklist 引用；此处仅作为自检项说明）
_WS = re.compile(r"\s+")


# ---------------------------------------------------------------- text/json
def read_text(path):
    """按 utf-8-sig / utf-8 / gb18030 顺序解码，最终以替换符兜底，绝不抛异常。"""
    with open(path, "rb") as f:
        data = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def read_json(path):
    """返回 (obj, errors)。坏 JSON / 坏编码不抛异常，错误进入列表。"""
    errors = []
    try:
        raw = read_text(path)
    except OSError as e:
        return None, ["read failed: %s" % e]
    try:
        return json.loads(raw), errors
    except ValueError as e:
        # 去掉可能的 BOM 后重试一次
        try:
            return json.loads(raw.lstrip("\ufeff")), errors
        except ValueError as e2:
            return None, ["json parse failed: %s" % e2]


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read_optional_text(path):
    if path and os.path.isfile(path):
        try:
            return read_text(path)
        except OSError:
            return ""
    return ""


# ---------------------------------------------------------------- determinism
def norm(s):
    return _WS.sub(" ", str(s or "")).strip()


def nfkc(s):
    try:
        return unicodedata.normalize("NFKC", s or "")
    except Exception:
        return s or ""


def stable_id(prefix, *parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8", errors="replace"))
        h.update(b"\x1f")
    return prefix + h.hexdigest()[:12]


def runtime_ts(case_data):
    """确定性时间戳：材料内时间戳 > RUNTIME_TS 环境变量 > 常量 "0"（非墙钟）。"""
    if isinstance(case_data, dict):
        for k in ("started_at", "created_at", "timestamp", "ts"):
            v = case_data.get(k)
            if v not in (None, "", 0):
                return str(v)
    v = os.environ.get("RUNTIME_TS")
    return str(v) if v else "0"


# ---------------------------------------------------------------- input
def discover_inputs(input_dir):
    """扫描输入目录：case.json / task.md / materials（固定排序、固定上限，确定性）。"""
    case_path = task_path = None
    materials = []
    roots = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["input dir missing: %s" % input_dir]

    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        files.sort()
        roots.append(root)
        for fn in files:
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                if case_path is None:
                    case_path = p
                continue
            if low == "task.md":
                if task_path is None:
                    task_path = p
                continue
            if low in ("result.json",):
                continue
            entry = {"path": p, "relative": os.path.relpath(p, input_dir).replace(os.sep, "/"),
                     "skipped": False, "reason": None}
            try:
                if os.path.getsize(p) > MAX_FILE_BYTES:
                    entry["skipped"] = True
                    entry["reason"] = "size > 2MB"
            except OSError:
                entry["skipped"] = True
                entry["reason"] = "unreadable"
            materials.append(entry)
    return case_path, task_path, materials, []


def classify_material(rel):
    low = rel.lower()
    if any(k in low for k in ("record", "study", "protocol", "data", "记录", "研究")):
        return "record"
    if any(k in low for k in ("draft", "manuscript", "原稿", "初稿", "成稿")):
        return "draft"
    if any(k in low for k in ("require", "edit", "instruction", "要求", "编辑", "说明", "guideline")):
        return "requirements"
    return "other"


def case_id_from(case_data, case_path, input_dir):
    if isinstance(case_data, dict):
        for k in ("id", "case_id", "caseId", "challenge_id"):
            if case_data.get(k):
                return str(case_data[k])
    if case_path:
        stem = os.path.splitext(os.path.basename(case_path))[0]
        if stem and stem != "case":
            return stem
    base = os.path.basename(os.path.normpath(input_dir))
    return base or "unknown"


def default_for(v):
    """按 output_contract 中的样例/类型给缺省值：None -> null，[] -> []，str -> null。"""
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {k: default_for(x) for k, x in v.items()}
    return None


def output_contract_of(case_data):
    if isinstance(case_data, dict):
        for k in ("output_contract", "outputContract", "output"):
            oc = case_data.get(k)
            if isinstance(oc, dict):
                return oc
    return {}


# ---------------------------------------------------------------- index/bootstrap
def build_material_index(input_dir, work_dir):
    case_path, task_path, materials, errs = discover_inputs(input_dir)
    case_data = None
    case_errors = []
    if case_path:
        case_data, case_errors = read_json(case_path)
    case_id = case_id_from(case_data, case_path, input_dir)
    contract = output_contract_of(case_data)

    mats = []
    for m in materials:
        if m["skipped"]:
            mats.append({
                "ref_id": stable_id("m", m["relative"]),
                "file": m["relative"], "kind": "other", "skipped": True,
                "reason": m["reason"], "chars": 0, "lines": 0, "sha256": None,
                "preview": "", "error": m["reason"],
            })
            continue
        txt = ""
        try:
            txt = read_text(m["path"])
        except OSError as e:
            mats.append({"ref_id": stable_id("m", m["relative"]), "file": m["relative"],
                         "kind": classify_material(m["relative"]), "skipped": True,
                         "reason": str(e), "chars": 0, "lines": 0, "sha256": None,
                         "preview": "", "error": str(e)})
            continue
        mats.append({
            "ref_id": stable_id("m", m["relative"]),
            "file": m["relative"],
            "kind": classify_material(m["relative"]),
            "skipped": False, "reason": None,
            "chars": len(txt), "lines": txt.count("\n") + 1,
            "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(),
            "preview": txt[:SNIPPET_CHARS],
            "error": None,
        })

    index = {
        "case_id": case_id,
        "input_dir": os.path.abspath(input_dir),
        "case_file": (os.path.relpath(case_path, input_dir).replace(os.sep, "/")
                      if case_path else None),
        "task_file": (os.path.relpath(task_path, input_dir).replace(os.sep, "/")
                      if task_path else None),
        "output_contract": contract,
        "case_errors": case_errors,
        "materials": mats,
        "conflicts": [],
        "gaps": [],
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)
    return index


# 固定字段：output_contract 中与这些键重名时，以本流程实际值优先（不覆盖）
CANONICAL_KEYS = {
    "case_id", "status", "result", "deliverable", "evidence", "sources",
    "uncertainties", "uncertainty", "pending_human", "change_log",
    "version_limits", "errors", "degradations",
}


def result_skeleton(case_data, case_id, contract, status):
    r = {"case_id": case_id, "status": status}
    for k, v in contract.items():
        if k not in CANONICAL_KEYS:
            r[k] = default_for(v)
    result_obj = {"text": None, "path": None}
    if isinstance(contract.get("result"), dict):
        for k, v in contract["result"].items():
            if k not in result_obj:
                result_obj[k] = default_for(v)
    r["result"] = result_obj
    r["deliverable"] = None
    r["evidence"] = []
    r["sources"] = []
    r["uncertainties"] = []
    r["uncertainty"] = {"count": 0, "summary": []}
    r["pending_human"] = []
    r["change_log"] = []
    r["version_limits"] = []
    r["errors"] = []
    r["degradations"] = []
    return r


def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：落盘 material_index + result.json 骨架。空输入/坏输入诚实降级。"""
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    index = build_material_index(input_dir, work_dir)

    case_path = index["case_file"]
    case_data = None
    if case_path:
        case_data, _ = read_json(os.path.join(input_dir, case_path))
    contract = index["output_contract"]
    case_id = index["case_id"]

    mats_ok = [m for m in index["materials"] if not m.get("skipped")]
    if not os.path.isdir(input_dir):
        status = "insufficient_evidence"
        note = "输入目录缺失"
    elif case_path is None:
        status = "insufficient_evidence"
        note = "缺少 case.json"
    elif not mats_ok:
        status = "insufficient_evidence"
        note = "未发现可读材料"
    elif index["case_errors"]:
        status = "input_error"
        note = "case.json 解析失败: %s" % "; ".join(index["case_errors"])
    else:
        status = "partial"
        note = "骨架已落盘，待执行正文修订与证据校验"

    result = result_skeleton(case_data, case_id, contract, status)
    result["change_log"].append({
        "ts": runtime_ts(case_data), "step": "step0_init",
        "note": note, "artifact": "material_index.json + result.json",
    })
    if not mats_ok:
        result["degradations"].append("材料缺失或全部跳过")
    write_json(os.path.join(output_dir, "result.json"), result)

    # 供后续步骤使用的契约元数据
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case_id, "output_contract": contract, "status": status,
    })
    return {"case_id": case_id, "status": status, "materials": len(mats_ok),
            "note": note, "result": os.path.join(output_dir, "result.json")}


# ---------------------------------------------------------------- hedge scan
def _scan_patterns():
    """候选防御性表达模式（仅标记、绝不自动删除；须对照材料人工判定）。

    分类：
      unfounded_doubt  无据疑虑（材料未报告却提示读者存疑）
      setup_then_deny  先设立再否认的强主张
      vague_hedge      反复削弱已有发现的空泛退让
      protected        必要限定候选（必须保留并核对，不可删除）
    """
    return [
        # kind, name, regex (case-insensitive)
        ("unfounded_doubt", "cannot_be_ruled_out",
         r"(cannot|cannot)\s+be\s+ruled\s+out|未被排除|不能排除"),
        ("unfounded_doubt", "unmeasured_confounders",
         r"unmeasured\s+(confound|residual)|residual\s+confound|未测(量)?的?(混杂|干扰)|残余混杂"),
        ("unfounded_doubt", "remains_unclear",
         r"remains\s+(unclear|unknown|uncertain)|remains\s+to\s+be\s+(determined|established)|仍(不|未)清楚|尚不明确"),
        ("unfounded_doubt", "possible_confound_explanation",
         r"(may|might|could)\s+be\s+(explained\s+by|due\s+to|attributable\s+to)|可能(是)?(由于|归因于)"),
        ("setup_then_deny", "all_cases_claim",
         r"\b(all|every|universal(ly)?|without\s+exception|broadly\s+applicable)\b|所有(情况|病例|场景)|普遍适用|无一例外"),
        ("setup_then_deny", "generalize_all",
         r"generaliz(e|able)\s+to\s+all|推广到(所有|全部)|适用于所有"),
        ("vague_hedge", "may_possibly",
         r"may\s+possibly|somewhat|could\s+(potentially|conceivably)|可能(或许|大概)"),
        ("vague_hedge", "perhaps",
         r"\bperhaps\b|大概|或许"),
        ("vague_hedge", "generic_further_research",
         r"further\s+(research|stud(ies|y))\s+(is|are)\s+(needed|required|warranted)|more\s+stud(ies|y)\s+(are\s+)?needed|(需要|有待)(进一步|更多)研究"),
        ("vague_hedge", "should_be_confirmed",
         r"should\s+be\s+(confirmed|validated|verified)|尚(需|待)(证实|验证|确认)"),
        ("protected", "negative_result",
         r"no\s+(significant|statistically\s+significant)\s+difference|did\s+not\s+differ|no\s+association|not\s+significant|non[- ]significant|无(统计学)?显著差异|未发现(显著)?(差异|关联)|阴性结果"),
        ("protected", "design_limit",
         r"non[- ]?randomi[sz]ed|observational|cross[- ]sectional|single[- ]?center|small\s+sample|非随机|观察性|横断面|单中心|样本(量)?(较小|有限)"),
        ("protected", "explicit_limitation",
         r"\blimit(ation|ed)\s+by\b|\blimitations?\b|should\s+be\s+interpreted\s+with\s+caution|局限(性|于|在于)|应谨慎解读"),
    ]


def scan_hedges(draft_path, work_dir):
    """确定性扫描候选冗余防御性表达，写 scan_report.json。返回按位置排序的报告。"""
    if not draft_path or not os.path.isfile(draft_path):
        return {"ok": False, "error": "draft missing: %s" % draft_path,
                "candidates": [], "written": None}
    text = read_text(draft_path)
    lines = text.splitlines()
    candidates = []
    for kind, name, pat in _scan_patterns():
        rx = re.compile(pat, re.IGNORECASE)
        for i, line in enumerate(lines, 1):
            for mm in rx.finditer(line):
                frag = norm(mm.group(0))
                candidates.append({
                    "id": stable_id("c", kind, name, i, mm.start()),
                    "kind": kind, "pattern": name,
                    "line": i, "char": mm.start() + 1,
                    "fragment": frag,
                    "needs_material_check": kind in ("unfounded_doubt", "setup_then_deny", "vague_hedge"),
                })
    candidates.sort(key=lambda c: (c["line"], c["char"], c["id"]))
    report = {"ok": True, "draft": os.path.basename(draft_path),
              "count": len(candidates), "candidates": candidates,
              "note": "仅标记候选，须逐条对照材料判定；protected 类一律保留并核对。"}
    out = os.path.join(work_dir, "scan_report.json")
    write_json(out, report)
    report["written"] = out
    return report


# ---------------------------------------------------------------- evidence
def _resolve_material_text(index, input_dir, ref_id):
    for m in index.get("materials", []):
        if m.get("ref_id") == ref_id and not m.get("skipped"):
            p = os.path.join(input_dir, m["file"])
            try:
                return read_text(p)
            except OSError:
                return None
    return None


def find_quote(text, quote):
    """在 text 中逐字匹配 quote（先空白归一，再 NFKC 归一），返回 (found, mode)。"""
    q = norm(quote)
    t = norm(text)
    if not q:
        return False, None
    if q in t:
        return True, "exact"
    qn = norm(nfkc(quote))
    tn = norm(nfkc(text))
    if qn and qn in tn:
        return True, "nfkc"
    return False, None


def locate_lines(text, locator):
    m = re.match(r"L\s*(\d+)(?:\s*[-~]\s*(\d+))?", (locator or "").strip())
    if not m:
        return None
    lines = text.splitlines()
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) else a
    if a < 1 or b < a or a > len(lines):
        return None
    return "\n".join(lines[a - 1:b])


def load_work_json(work_dir, name):
    p = os.path.join(work_dir, name)
    if not os.path.isfile(p):
        return None, "missing: %s" % name
    obj, errs = read_json(p)
    return obj, ("; ".join(errs) if errs else None)


def validate_evidence(draft_path, index_path, work_dir):
    """校验 edit_plan.json：每条改动有 locator+quote、original 在稿内、quote 逐字在材料内。"""
    index, ierr = read_json(index_path)
    if ierr:
        return {"ok": False, "errors": [ierr], "edits": [], "violations": []}
    input_dir = index.get("input_dir", os.path.dirname(index_path))
    draft = read_optional_text(draft_path)
    plan, perr = load_work_json(work_dir, "edit_plan.json")

    report = {"ok": True, "errors": [], "edits": [], "violations": [],
              "uncertainties": []}
    if perr:
        report["ok"] = False
        report["errors"].append("edit_plan.json 不可读或缺失：%s" % perr)
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report

    edits = plan.get("edits") or []
    if not isinstance(edits, list):
        report["ok"] = False
        report["errors"].append("edit_plan.edits 不是列表")
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report

    seen = set()
    for e in edits:
        row = {"id": e.get("id") or stable_id("e", json.dumps(e, sort_keys=True, ensure_ascii=False)),
               "kind": e.get("kind"), "action": e.get("action"), "ok": True, "issues": []}
        if not e.get("id"):
            row["issues"].append("缺 id")
        elif e["id"] in seen:
            row["issues"].append("重复 id")
        seen.add(row["id"])
        if not e.get("original"):
            row["issues"].append("缺 original（原文字串）")
        if not e.get("revised") and e.get("action") != "remove":
            row["issues"].append("缺 revised")
        if not e.get("reason"):
            row["issues"].append("缺 reason（改动依据说明）")

        if e.get("original") and draft:
            found, mode = find_quote(draft, e["original"])
            if not found:
                row["issues"].append("original 未在稿内逐字命中")

        evs = e.get("evidence") or []
        if not evs:
            row["issues"].append("缺 evidence（材料依据）")
        for k, ev in enumerate(evs):
            ref = ev.get("ref_id")
            q = ev.get("quote")
            if not ref:
                row["issues"].append("evidence[%d] 缺 ref_id" % k)
                continue
            if not q:
                row["issues"].append("evidence[%d] 缺 quote" % k)
                continue
            mtxt = _resolve_material_text(index, input_dir, ref)
            if mtxt is None:
                row["issues"].append("evidence[%d] ref_id=%s 不可解析" % (k, ref))
                continue
            loc = ev.get("locator") or ""
            scope = locate_lines(mtxt, loc) if loc else None
            target = scope if scope is not None else mtxt
            found, mode = find_quote(target, q)
            if not found:
                row["issues"].append("evidence[%d] quote 未在材料 %s 逐字命中" % (k, ref))
            if loc and scope is None:
                row["issues"].append("evidence[%d] locator 无法解析：%s" % (k, loc))

        row["ok"] = not row["issues"]
        if not row["ok"]:
            report["ok"] = False
        report["edits"].append(row)

    report["violations"] = [
        "%s: %s" % (e["id"], iss) for e in report["edits"] for iss in e["issues"]
    ]
    report["uncertainties"] = list(report["violations"])
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------- consistency
def check_consistency(draft_path, index_path, work_dir, result_path=None):
    """边界保护与一致性：protected_items 逐字仍在修订稿内；改动说明覆盖改动；result.json 合法。"""
    draft = read_optional_text(draft_path)
    report = {"ok": True, "checks": [], "violations": [], "uncertainties": []}

    # 1) 修订稿存在且非空
    if not draft:
        report["violations"].append("revised.md 缺失或为空")
        report["ok"] = False
    report["checks"].append({"name": "revised.md_exists", "ok": bool(draft)})

    # 2) 受保护内容逐字仍在（边界保护核心）
    prot, perr = load_work_json(work_dir, "protected_items.json")
    kept_ok = True
    if perr:
        report["violations"].append("protected_items.json 缺失：无法校验边界保护（%s）" % perr)
        kept_ok = False
    else:
        items = (prot or {}).get("items") or []
        for it in items:
            q = it.get("quote")
            if not q:
                report["violations"].append("protected item 缺 quote")
                kept_ok = False
                continue
            found, mode = find_quote(draft, q)
            if not found:
                report["violations"].append(
                    "受保护内容被删/改动：kind=%s locator=%s" % (it.get("kind"), it.get("locator")))
                kept_ok = False
    report["checks"].append({"name": "protected_content_preserved", "ok": kept_ok})

    # 3) 改动说明覆盖全部 edit id
    plan, eerr = load_work_json(work_dir, "edit_plan.json")
    notes = read_optional_text(os.path.join(os.path.dirname(draft_path or "."), "change_notes.md"))
    cov_ok = True
    if not eerr and isinstance(plan, dict) and isinstance(plan.get("edits"), list):
        for e in plan["edits"]:
            eid = e.get("id") or stable_id("e", json.dumps(e, sort_keys=True, ensure_ascii=False))
            if eid and eid not in notes:
                report["violations"].append("change_notes.md 未覆盖改动 %s" % eid)
                cov_ok = False
    report["checks"].append({"name": "change_notes_cover_edits", "ok": cov_ok})

    # 4) result.json 合法且关键字段齐备
    res_ok = True
    if result_path and os.path.isfile(result_path):
        res, rerr = read_json(result_path)
        if rerr or not isinstance(res, dict):
            report["violations"].append("result.json 不可解析")
            res_ok = False
        else:
            for k in ("case_id", "status", "result", "evidence", "uncertainties", "sources", "change_log"):
                if k not in res:
                    report["violations"].append("result.json 缺字段 %s" % k)
                    res_ok = False
            if res.get("status") not in STATUSES:
                report["violations"].append("result.json.status 非法")
                res_ok = False
    report["checks"].append({"name": "result_json_valid", "ok": res_ok})

    # 5) 残留悬空标记
    for tok, name in ((r"\[待确认\]", "待确认"), (r"\[冲突待确认\]", "冲突待确认"),
                      (r"\[无法解析\]", "无法解析"), (r"\[缺失\]", "缺失")):
        if re.search(tok, draft or ""):
            report["violations"].append("修订稿残留未处理标记：%s" % name)
            res_ok = False
    report["checks"].append({"name": "no_dangling_markers", "ok": not bool(
        re.search(r"\[待确认\]|\[冲突待确认\]|\[无法解析\]|\[缺失\]", draft or ""))})

    report["ok"] = kept_ok and cov_ok and res_ok and bool(draft) and report["ok"]
    if not report["ok"]:
        report["uncertainties"] = report["violations"]
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------- merge
def merge_reports(result_path, work_dir):
    """合并 evidence/check 报告回 result.json，回填 sources/uncertainty/change_log，诚实提升状态。"""
    ev, _ = load_work_json(work_dir, "evidence_report.json")
    chk, _ = load_work_json(work_dir, "check_report.json")
    plan, _ = load_work_json(work_dir, "edit_plan.json")
    prot, _ = load_work_json(work_dir, "protected_items.json")

    if not os.path.isfile(result_path):
        return {"ok": False, "error": "result.json 不存在，请先运行 init"}
    result, rerr = read_json(result_path)
    if rerr or not isinstance(result, dict):
        return {"ok": False, "error": "result.json 不可解析"}

    output_dir = os.path.dirname(result_path)
    revised_p = os.path.join(output_dir, "revised.md")
    notes_p = os.path.join(output_dir, "change_notes.md")
    revised = read_optional_text(revised_p)

    ts = result.get("change_log") and result["change_log"][0].get("ts") or "0"

    # 证据来源
    sources = []
    edits = (plan or {}).get("edits") or []
    for e in edits:
        for k, evi in enumerate(e.get("evidence") or []):
            sources.append({
                "edit_id": e.get("id"),
                "ref_id": evi.get("ref_id"),
                "locator": evi.get("locator"),
                "quote": evi.get("quote"),
                "role": evi.get("role"),
            })

    # 不确定性
    uncertainties = []
    if ev is None:
        uncertainties.append({"scope": "evidence", "items": ["evidence_report.json 缺失（未运行 evidence）"]})
    elif ev.get("violations"):
        uncertainties.append({"scope": "evidence", "items": ev["violations"]})
    if chk is None:
        uncertainties.append({"scope": "consistency", "items": ["check_report.json 缺失（未运行 check）"]})
    elif chk.get("violations"):
        uncertainties.append({"scope": "consistency", "items": chk["violations"]})

    ev_ok = bool(ev and ev.get("ok"))
    chk_ok = bool(chk and chk.get("ok"))
    deliverable_ok = bool(revised.strip()) and os.path.isfile(notes_p)
    unresolved = bool(uncertainties)

    if not deliverable_ok:
        status = "partial"
    elif ev_ok and chk_ok and not unresolved:
        status = "complete"
    else:
        status = "partial"

    result["status"] = status
    result["result"] = {"text": revised if revised else None,
                        "path": "revised.md" if revised else None}
    if "result.text" in result:  # 兼容扁平 output_contract 键
        result["result.text"] = revised if revised else None
    result["deliverable"] = "revised.md" if revised else None
    result["evidence"] = edits
    result["sources"] = sources
    result["uncertainties"] = uncertainties
    result["uncertainty"] = {"count": len(uncertainties),
                             "summary": [u.get("scope") for u in uncertainties]}
    result["version_limits"] = [str(v) for v in (result.get("version_limits") or [])]
    result["change_log"].append({
        "ts": ts, "step": "step4_merge",
        "note": "merge: status=%s, edits=%d, sources=%d, uncertainties=%d"
                % (status, len(edits), len(sources), len(uncertainties)),
    })
    write_json(result_path, result)
    return {"ok": True, "status": status, "edits": len(edits),
            "sources": len(sources), "uncertainties": len(uncertainties),
            "result": result_path}


# ---------------------------------------------------------------- selfcheck
def selfcheck():
    """最小夹具全流程自检（含确定性：同一夹具跑两遍结果一致）。"""
    checks = []
    root = tempfile.mkdtemp(prefix="hedge_selftest_")

    def fixture(tmp):
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        wrk = os.path.join(tmp, "work")
        mats = os.path.join(inp, "materials")
        os.makedirs(mats, exist_ok=True)
        write_json(os.path.join(inp, "case.json"), {
            "id": "fixture-1",
            "output_contract": {"result.text": None, "evidence": [], "status": "partial", "uncertainties": []},
            "started_at": "2026-01-01T00:00:00Z",
        })
        write_text(os.path.join(inp, "task.md"), "# 固定夹具\n去除冗余防御性表达。\n")
        write_text(os.path.join(mats, "record.md"),
                   "Patients were not randomized to treatment.\n"
                   "There was no significant difference between the two groups.\n"
                   "This study is limited by its single-center design.\n"
                   "All analyses were adjusted for age and sex.\n")
        write_text(os.path.join(mats, "draft.md"),
                   "We found a difference between groups.\n"
                   "It cannot be ruled out that unmeasured confounders explain these results.\n"
                   "Patients were not randomized to treatment.\n"
                   "There was no significant difference between the two groups.\n"
                   "This study is limited by its single-center design.\n")
        return inp, out, wrk

    inp, out, wrk = fixture(os.path.join(root, "run1"))
    r = bootstrap_result(inp, out, wrk)
    checks.append({"name": "bootstrap", "ok": r["status"] == "partial"})

    # 受保护内容（边界保护）
    write_json(os.path.join(wrk, "protected_items.json"), {"items": [
        {"id": "p1", "kind": "design_limit", "locator": "L3",
         "quote": "Patients were not randomized to treatment."},
        {"id": "p2", "kind": "negative_result", "locator": "L4",
         "quote": "There was no significant difference between the two groups."},
        {"id": "p3", "kind": "reported_limitation", "locator": "L5",
         "quote": "This study is limited by its single-center design."},
    ]})
    # 编辑计划（删除无据疑虑，证据来自 record 的"仅调整年龄性别"）
    write_json(os.path.join(wrk, "edit_plan.json"), {"edits": [
        {"id": "e1", "kind": "unfounded_doubt", "action": "remove",
         "locator": "para2.sent1",
         "original": "It cannot be ruled out that unmeasured confounders explain these results.",
         "revised": "",
         "reason": "材料仅报告年龄与性别调整，未报告未测混杂；删除无据疑虑",
         "evidence": [{"ref_id": None,
                       "locator": "L4", "quote": "All analyses were adjusted for age and sex.",
                       "role": "supports_removal"}]},
    ]})
    # 修正 ref_id（按真实索引的 ref_id）
    idx, _ = read_json(os.path.join(wrk, "material_index.json"))
    ref_id = next(m["ref_id"] for m in idx["materials"] if m["file"].endswith("record.md"))
    plan, _ = read_json(os.path.join(wrk, "edit_plan.json"))
    plan["edits"][0]["evidence"][0]["ref_id"] = ref_id
    write_json(os.path.join(wrk, "edit_plan.json"), plan)

    # 修订稿：删掉冗余句，保留受保护句
    write_text(os.path.join(out, "revised.md"),
               "We found a difference between groups.\n"
               "Patients were not randomized to treatment.\n"
               "There was no significant difference between the two groups.\n"
               "This study is limited by its single-center design.\n")
    write_text(os.path.join(out, "change_notes.md"),
               "主要改动\n\n- e1 删除无据疑虑：材料未报告未测混杂。\n")

    ev = validate_evidence(os.path.join(inp, "materials", "draft.md"),
                           os.path.join(wrk, "material_index.json"), wrk)
    chk = check_consistency(os.path.join(out, "revised.md"),
                            os.path.join(wrk, "material_index.json"), wrk,
                            result_path=os.path.join(out, "result.json"))
    mg = merge_reports(os.path.join(out, "result.json"), wrk)
    checks.append({"name": "evidence", "ok": ev.get("ok", False)})
    checks.append({"name": "consistency", "ok": chk.get("ok", False)})
    checks.append({"name": "merge_complete", "ok": mg.get("status") == "complete"})

    # 确定性：同一夹具跑两遍，result.json 内容一致
    inp2, out2, wrk2 = fixture(os.path.join(root, "run2"))
    bootstrap_result(inp2, out2, wrk2)
    idx2, _ = read_json(os.path.join(wrk2, "material_index.json"))
    ref2 = next(m["ref_id"] for m in idx2["materials"] if m["file"].endswith("record.md"))
    write_json(os.path.join(wrk2, "protected_items.json"), {"items": [
        {"id": "p1", "kind": "design_limit", "locator": "L3",
         "quote": "Patients were not randomized to treatment."},
        {"id": "p2", "kind": "negative_result", "locator": "L4",
         "quote": "There was no significant difference between the two groups."},
        {"id": "p3", "kind": "reported_limitation", "locator": "L5",
         "quote": "This study is limited by its single-center design."}]})
    write_json(os.path.join(wrk2, "edit_plan.json"), {"edits": [
        {"id": "e1", "kind": "unfounded_doubt", "action": "remove",
         "locator": "para2.sent1",
         "original": "It cannot be ruled out that unmeasured confounders explain these results.",
         "revised": "", "reason": "材料仅报告年龄与性别调整，未报告未测混杂；删除无据疑虑",
         "evidence": [{"ref_id": ref2, "locator": "L4",
                       "quote": "All analyses were adjusted for age and sex.", "role": "supports_removal"}]}]})
    write_text(os.path.join(out2, "revised.md"),
               "We found a difference between groups.\n"
               "Patients were not randomized to treatment.\n"
               "There was no significant difference between the two groups.\n"
               "This study is limited by its single-center design.\n")
    write_text(os.path.join(out2, "change_notes.md"), "主要改动\n\n- e1 删除无据疑虑。\n")
    validate_evidence(os.path.join(inp2, "materials", "draft.md"),
                      os.path.join(wrk2, "material_index.json"), wrk2)
    check_consistency(os.path.join(out2, "revised.md"),
                      os.path.join(wrk2, "material_index.json"), wrk2,
                      result_path=os.path.join(out2, "result.json"))
    merge_reports(os.path.join(out2, "result.json"), wrk2)
    r1, _ = read_json(os.path.join(out, "result.json"))
    r2, _ = read_json(os.path.join(out2, "result.json"))
    # 去除 run1/run2 目录名差异后比较（外部绝对路径不参与语义比较）
    def strip_paths(o):
        s = json.dumps(o, ensure_ascii=False, sort_keys=True)
        s = s.replace(root.replace("\\", "/"), "<ROOT>").replace(root, "<ROOT>")
        return s
    same = strip_paths(r1) == strip_paths(r2)
    checks.append({"name": "determinism_two_runs", "ok": same})

    # 边界用例：空目录 / 坏 JSON
    empty = os.path.join(root, "empty")
    os.makedirs(empty, exist_ok=True)
    eo, ew = os.path.join(root, "eo"), os.path.join(root, "ew")
    rb = bootstrap_result(empty, eo, ew)
    checks.append({"name": "empty_input_insufficient_evidence",
                   "ok": rb["status"] == "insufficient_evidence"})

    bad = os.path.join(root, "bad")
    os.makedirs(bad, exist_ok=True)
    write_text(os.path.join(bad, "case.json"), "{ not valid json")
    write_text(os.path.join(bad, "materials", "x.md"), "hello\n")
    bo, bw = os.path.join(root, "bo"), os.path.join(root, "bw")
    os.makedirs(os.path.join(bad, "materials"), exist_ok=True)
    rb2 = bootstrap_result(bad, bo, bw)
    checks.append({"name": "bad_json_input_error", "ok": rb2["status"] == "input_error"})

    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "checks": checks, "root": root}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selfcheck", action="store_true")
    args = ap.parse_args()
    if args.selfcheck:
        rep = selfcheck()
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        sys.exit(0 if rep.get("ok") else 1)
