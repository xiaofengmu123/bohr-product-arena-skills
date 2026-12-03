#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 学术论文写作 Skill 的共享实现（仅 Python 标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。职责：
  * 输入发现与容错读取（utf-8-sig / 坏 JSON / 空目录 / 超限文件）
  * 落盘 result.json 骨架与三份结构化中间表示
    （plan.json / figure_model.json / material_index.json）
  * 证据溯源校验（[S:] / [C:] 与材料索引、文献条目对齐）
  * 一致性检查（章节 / 图表 / 引用 / 待核标记 / 冲突）
  * 报告合并与状态判定（诚实回填 sources / uncertainty / change_log）
  * 最小夹具自检（空输入、坏 JSON、正常路径均不崩溃）

本文件不生成任何科研内容，只保证"输入可解析、输出可复核、失败可解释"。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")
DEFAULT_CONTRACT_FIELDS = ("deliverable", "fact_source_map", "version_limits")
PENDING_MARKERS = ("待确认", "缺失", "冲突待确认", "无法解析", "待核")
MAX_FILE_BYTES = 2 * 1024 * 1024

MARK_S = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
MARK_C = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
REF_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(参考文献|references|bibliography)\b", re.I)
FIGURE_LABEL_RE = re.compile(r"^[（(]?(图|Figure|Fig\.?)\s*(\d+)", re.I)
TABLE_LABEL_RE = re.compile(r"^[（(]?(表|Table)\s*(\d+)", re.I)


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path) -> tuple:
    """容错读取文本。返回 (text, error)。"""
    try:
        raw = Path(path).read_bytes()
    except Exception as exc:  # noqa: BLE001
        return None, f"read failed: {exc}"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return None, "no compatible encoding"


def load_json_any(path) -> tuple:
    """容错读取 JSON。返回 (obj, error)。"""
    text, err = read_text(path)
    if err is not None:
        return None, err
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, f"bad JSON: {exc}"


def dump_json(obj, path) -> tuple:
    """写出 JSON（UTF-8，确定性缩进）。返回 (path, error)。"""
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(
            json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return str(path), None
    except Exception as exc:  # noqa: BLE001
        return None, f"write failed: {exc}"


def discover_inputs(input_dir: str) -> list:
    """扫描输入目录，返回文件信息列表；超限文件标记 skipped。"""
    out = []
    root = Path(input_dir)
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            size = -1
        out.append(
            {
                "path": str(p),
                "rel": str(p.relative_to(root)).replace(os.sep, "/"),
                "size": size,
                "skipped": size > MAX_FILE_BYTES,
                "suffix": p.suffix.lower(),
            }
        )
    return out


def case_id_from(case, case_path: str) -> str:
    if isinstance(case, dict):
        for key in ("id", "case_id", "caseId"):
            val = case.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    try:
        return Path(case_path).stem
    except Exception:  # noqa: BLE001
        return "unknown_case"


def contract_fields_from(case) -> list:
    """提取 output_contract 字段；缺失时退回默认三字段。"""
    if isinstance(case, dict):
        oc = case.get("output_contract")
        if isinstance(oc, dict) and oc:
            return [str(k) for k in oc.keys()]
        if isinstance(oc, (list, tuple)) and oc:
            return [str(k) for k in oc]
    return list(DEFAULT_CONTRACT_FIELDS)


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """前 3 分钟必做：落盘 result.json 骨架 + 三份中间表示。"""
    ts = now_iso()
    files = discover_inputs(input_dir)
    case_path = _find_case_json(files)
    case = None
    case_err = None
    if case_path is not None:
        case, case_err = load_json_any(case_path)

    cid = case_id_from(case, case_path or "case.json")
    fields = contract_fields_from(case)
    evidence_inputs = [f for f in files if not f["skipped"]]

    # 空输入或坏 case.json 的诚实降级
    status = "partial"
    errors = []
    degradations = []
    if case_path is None:
        status = "insufficient_evidence"
        errors.append("no case.json found under input dir")
    elif case_err is not None:
        status = "input_error"
        errors.append(f"case.json unreadable: {case_err}")
    if case_path is not None and case is None:
        degradations.append("case.json parsed as empty; using defaults")

    result = {"case_id": cid, "status": status}
    for field in fields:
        result[field] = None
    result.update(
        {
            "sources": [],
            "uncertainty": [],
            "pending_human": [],
            "errors": errors,
            "degradations": degradations,
            "change_log": [
                {
                    "ts": ts,
                    "step": "init",
                    "note": f"落盘骨架：发现 {len(evidence_inputs)} 个可用输入文件"
                    + (f"，{len(files) - len(evidence_inputs)} 个超限被跳过" if len(files) > len(evidence_inputs) else ""),
                }
            ],
        }
    )

    plan = {
        "case_id": cid,
        "generated_at": ts,
        "audience": None,
        "genre": None,
        "format": "markdown",
        "citation_style": None,
        "target_words": None,
        "sections": [],
        "glossary": [],
        "constraints": [],
        "status": "skeleton",
    }
    figure_model = {
        "case_id": cid,
        "generated_at": ts,
        "figures": [],
        "tables": [],
        "status": "skeleton",
    }
    material_index = {
        "case_id": cid,
        "generated_at": ts,
        "materials": [],
        "conflicts": [],
        "gaps": [],
        "status": "skeleton",
    }

    for dirpath, obj, name in (
        (output_dir, result, "result.json"),
        (work_dir, plan, "plan.json"),
        (work_dir, figure_model, "figure_model.json"),
        (work_dir, material_index, "material_index.json"),
    ):
        p, err = dump_json(obj, os.path.join(dirpath, name))
        if err is not None:
            errors.append(f"{name} 落盘失败: {err}")

    # 收口元信息（供后续命令复用）
    contract_meta = {
        "case_id": cid,
        "contract_fields": fields,
        "case_path": case_path,
        "input_files": files,
        "generated_at": ts,
    }
    dump_json(contract_meta, os.path.join(work_dir, "contract_meta.json"))

    return result


def _find_case_json(files: list):
    """在输入文件列表中定位 case.json（大小写不敏感、可嵌套）。"""
    for f in files:
        if f["rel"].lower().split("/")[-1] in ("case.json", "case_input.json"):
            return f["path"]
    return None


def _heading_depth(line: str):
    m = HEADING_RE.match(line)
    if not m:
        return None, None
    return len(m.group(1)), m.group(2).strip()


def _collect_index_keys(index):
    """从 material_index 提取 claim_id 集合与 citation key 集合。"""
    claims, citations = {}, {}
    if not isinstance(index, dict):
        return claims, citations
    for mat in index.get("materials", []) or []:
        if not isinstance(mat, dict):
            continue
        for c in mat.get("claims", []) or []:
            if isinstance(c, dict) and c.get("claim_id"):
                claims[c["claim_id"]] = {
                    "locator": c.get("locator"),
                    "quote": c.get("quote"),
                    "material": mat.get("material_id"),
                }
        for ref in mat.get("citations", []) or []:
            if isinstance(ref, dict) and ref.get("key"):
                citations[ref["key"]] = ref
    return claims, citations


def _scan_draft(draft_text):
    """抽取草稿中的 [S:]/[C:]、待核标记、章节与图表编号、参考文献块。"""
    s_marks, c_marks, pending = [], [], []
    headings = []
    ref_block_lines = []
    in_ref = False
    figure_labels, table_labels = set(), set()
    for lineno, line in enumerate(draft_text.splitlines(), 1):
        depth, title = _heading_depth(line)
        if depth is not None:
            headings.append({"depth": depth, "title": title, "line": lineno})
            in_ref = bool(REF_HEADING_RE.match(line))
            continue
        if in_ref:
            ref_block_lines.append(line)
        for m in MARK_S.finditer(line):
            s_marks.append({"id": m.group(1), "line": lineno})
        for m in MARK_C.finditer(line):
            c_marks.append({"key": m.group(1), "line": lineno})
        for mark in PENDING_MARKERS:
            if f"[{mark}]" in line:
                pending.append({"marker": mark, "line": lineno})
        fm = FIGURE_LABEL_RE.search(line)
        if fm:
            figure_labels.add(fm.group(2))
        tm = TABLE_LABEL_RE.search(line)
        if tm:
            table_labels.add(tm.group(2))
    ref_block = "\n".join(ref_block_lines)
    return {
        "s_marks": s_marks,
        "c_marks": c_marks,
        "pending": pending,
        "headings": headings,
        "ref_block": ref_block,
        "figure_labels": figure_labels,
        "table_labels": table_labels,
    }


def validate_evidence(draft_path, index_path, figure_path=None, work_dir=None):
    """证据溯源校验：每个 [S:] 可解析到 claim（含 locator+quote），每个 [C:] 可解析到文献。"""
    draft_text, err = read_text(draft_path)
    if err is not None:
        return {"ok": False, "error": f"draft unreadable: {err}"}
    index, ierr = load_json_any(index_path)
    if ierr is not None:
        return {"ok": False, "error": f"index unreadable: {ierr}"}
    claims, citations = _collect_index_keys(index)
    scan = _scan_draft(draft_text)

    dangling_s, missing_locator, missing_quote = [], [], []
    for m in scan["s_marks"]:
        rec = claims.get(m["id"])
        if rec is None:
            dangling_s.append(m)
            continue
        if not rec.get("locator"):
            missing_locator.append({"claim_id": m["id"], "line": m["line"]})
        if not rec.get("quote"):
            missing_quote.append({"claim_id": m["id"], "line": m["line"]})

    dangling_c = [m for m in scan["c_marks"] if m["key"] not in citations]

    # 索引中"已定义未使用"的条目，供清理装饰性引用
    used_claim_ids = {m["id"] for m in scan["s_marks"]}
    used_cit_keys = {m["key"] for m in scan["c_marks"]}
    unused_claims = sorted(set(claims) - used_claim_ids)
    unused_citations = sorted(set(citations) - used_cit_keys)

    ok = not (dangling_s or dangling_c or missing_locator or missing_quote)
    report = {
        "generated_at": now_iso(),
        "draft": draft_path,
        "index": index_path,
        "ok": ok,
        "summary": {
            "claims_used": len(used_claim_ids),
            "citations_used": len(used_cit_keys),
            "dangling_s": dangling_s,
            "dangling_c": dangling_c,
            "missing_locator": missing_locator,
            "missing_quote": missing_quote,
            "unused_claims": unused_claims,
            "unused_citations": unused_citations,
        },
    }
    if work_dir:
        dump_json(report, os.path.join(work_dir, "evidence_report.json"))
    return report


def check_consistency(draft_path, plan_path=None, index_path=None,
                      figure_path=None, work_dir=None, result_path=None):
    """三查：章节齐备 / 图表编号与图注 / 引用定义与待核标记覆盖。"""
    draft_text, err = read_text(draft_path)
    if err is not None:
        return {"ok": False, "error": f"draft unreadable: {err}"}
    scan = _scan_draft(draft_text)

    issues = []
    missing_sections = []
    plan = None
    if plan_path and os.path.exists(plan_path):
        plan, _ = load_json_any(plan_path)
        if isinstance(plan, dict):
            required = [s for s in (plan.get("sections") or []) if isinstance(s, dict) and s.get("required")]
            heading_titles = " | ".join(h["title"].lower() for h in scan["headings"])
            for s in required:
                t = str(s.get("title", "")).lower()
                if t and t not in heading_titles and not any(t in h for h in heading_titles.split("|")):
                    missing_sections.append({"id": s.get("id"), "title": s.get("title")})
            if missing_sections:
                issues.append({"kind": "missing_section", "items": missing_sections})

    figure_mismatch, figure_gaps = [], []
    figure_model = None
    if figure_path and os.path.exists(figure_path):
        figure_model, _ = load_json_any(figure_path)
        if isinstance(figure_model, dict):
            declared = set()
            for i, fig in enumerate(figure_model.get("figures", []) or [], 1):
                if isinstance(fig, dict):
                    declared.add(str(fig.get("figure_id") or i))
            # 草稿中出现的图号若不在模型中记录，标为 mismatch
            for lbl in sorted(scan["figure_labels"], key=lambda x: _num(x)):
                if lbl not in declared and not any(
                    str(f.get("label", "")).endswith(lbl) or str(f.get("figure_id", "")) == lbl
                    for f in (figure_model.get("figures") or [])
                ):
                    figure_mismatch.append({"figure": lbl, "issue": "正文引用未在 figure_model 登记"})
            # 模型中编号连续的图在正文缺失 → gap
            ids = sorted((int(_num(str(f.get("figure_id") or ""))) for f in (figure_model.get("figures") or []) if _num(str(f.get("figure_id") or ""))), key=int)
            used = sorted((int(_num(x)) for x in scan["figure_labels"] if _num(x)), key=int)
            for n in ids:
                if n not in used:
                    figure_gaps.append({"figure": n, "issue": "figure_model 中登记但正文未引用"})
            if figure_mismatch:
                issues.append({"kind": "figure_mismatch", "items": figure_mismatch})
            if figure_gaps:
                issues.append({"kind": "figure_gap", "items": figure_gaps})

    undefined_citations = []
    for m in scan["c_marks"]:
        if f"[C:{m['key']}]" not in scan["ref_block"]:
            undefined_citations.append({"key": m["key"], "line": m["line"]})
    if undefined_citations:
        issues.append({"kind": "citation_not_defined_in_references", "items": undefined_citations})

    uncovered_pending = []
    result = None
    if result_path and os.path.exists(result_path):
        result, _ = load_json_any(result_path)
        if isinstance(result, dict):
            covered = json.dumps(result.get("uncertainty", []) or [], ensure_ascii=False)
            for p in scan["pending"]:
                if f"[{p['marker']}]" not in covered:
                    uncovered_pending.append(p)
            if uncovered_pending:
                issues.append({"kind": "pending_not_recorded_in_uncertainty", "items": uncovered_pending})

    # 材料冲突未在正文显式标注
    conflicts_unmarked = []
    if index_path and os.path.exists(index_path):
        index, _ = load_json_any(index_path)
        if isinstance(index, dict) and index.get("conflicts"):
            for c in index["conflicts"]:
                if "冲突待确认" not in draft_text:
                    conflicts_unmarked.append(c)
            if conflicts_unmarked:
                issues.append({"kind": "conflict_not_marked_in_draft", "items": conflicts_unmarked})

    ok = not issues
    report = {
        "generated_at": now_iso(),
        "draft": draft_path,
        "ok": ok,
        "summary": {
            "headings": [h["title"] for h in scan["headings"]],
            "missing_sections": missing_sections,
            "figure_mismatch": figure_mismatch,
            "figure_gaps": figure_gaps,
            "undefined_citations": undefined_citations,
            "uncovered_pending": uncovered_pending,
            "conflicts_unmarked": conflicts_unmarked,
            "issues": issues,
        },
    }
    if work_dir:
        dump_json(report, os.path.join(work_dir, "check_report.json"))
    return report


def _num(s):
    m = re.search(r"\d+", s or "")
    return int(m.group()) if m else 0


def merge_reports(result_path, work_dir):
    """把 evidence/check 报告合并回 result.json，回填 sources/uncertainty，诚实更新 status。"""
    result, err = load_json_any(result_path)
    if err is not None:
        return {"ok": False, "error": f"result unreadable: {err}"}
    if not isinstance(result, dict):
        return {"ok": False, "error": "result is not an object"}

    ev, _ = load_json_any(os.path.join(work_dir, "evidence_report.json"))
    chk, _ = load_json_any(os.path.join(work_dir, "check_report.json"))
    ts = now_iso()

    # sources 回填：唯一化（按 claim_id / key）
    sources = list(result.get("sources", []) or [])
    seen = {json.dumps(s, ensure_ascii=False, sort_keys=True) for s in sources}
    if isinstance(ev, dict):
        for d in ev.get("summary", {}).get("dangling_s", []) or []:
            item = {"kind": "dangling_claim", "claim_id": d.get("id"), "line": d.get("line"), "ts": ts}
            _add_unique(sources, item, seen)
    if isinstance(chk, dict):
        for issue in chk.get("summary", {}).get("issues", []) or []:
            for it in issue.get("items", []) or []:
                item = {"kind": issue.get("kind"), **it, "ts": ts}
                _add_unique(sources, item, seen)
    result["sources"] = sources

    # uncertainty 覆盖全部待核标记
    unc = list(result.get("uncertainty", []) or [])
    seen_u = {json.dumps(u, ensure_ascii=False, sort_keys=True) for u in unc}
    if isinstance(chk, dict):
        for p in chk.get("summary", {}).get("uncovered_pending", []) or []:
            _add_unique(unc, {"marker": p.get("marker"), "line": p.get("line"), "ts": ts}, seen_u)
    result["uncertainty"] = unc

    # 状态判定
    outdir = os.path.dirname(os.path.abspath(result_path))
    deliverable_ok = _deliverable_exists(result, outdir)
    ev_ok = bool(ev and isinstance(ev, dict) and ev.get("ok"))
    chk_ok = bool(chk and isinstance(chk, dict) and chk.get("ok"))
    unresolved = bool(result.get("errors")) or bool(
        isinstance(ev, dict) and ev.get("summary", {}).get("dangling_s")
    ) or bool(isinstance(ev, dict) and ev.get("summary", {}).get("dangling_c"))
    if not deliverable_ok:
        new_status = "partial"
    elif unresolved:
        new_status = "partial"
    elif ev_ok and chk_ok:
        new_status = "complete"
    else:
        new_status = "partial"
    result["status"] = new_status

    result["change_log"] = list(result.get("change_log", []) or [])
    result["change_log"].append(
        {
            "ts": ts,
            "step": "merge",
            "note": (
                f"合并 evidence={ev_ok} / check={chk_ok} / deliverable={deliverable_ok}，"
                f"状态更新为 {new_status}"
            ),
        }
    )
    dump_json(result, result_path)
    return {"ok": True, "status": new_status, "result": result_path}


def _add_unique(lst, item, seen):
    key = json.dumps(item, ensure_ascii=False, sort_keys=True)
    if key not in seen:
        seen.add(key)
        lst.append(item)


def _deliverable_exists(result, outdir):
    for key in ("deliverable", "manuscript", "output_file", "artifact"):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            if os.path.exists(val) or os.path.exists(os.path.join(outdir, val)):
                return True
    # 约定主稿件名（未写 deliverable 时按输出目录探名）
    for name in ("manuscript.md", "paper.md", "revised_manuscript.md"):
        if os.path.exists(os.path.join(outdir, name)):
            return True
    return False


def selfcheck():
    """最小夹具自检：正常路径 + 空目录 + 坏 JSON 均需给出合法结果且不崩溃。"""
    tmp = tempfile.mkdtemp(prefix="skill_selfcheck_")
    rep = {"ok": True, "checks": []}
    try:
        # 1) 正常路径
        inp, out, work = (os.path.join(tmp, "in"), os.path.join(tmp, "out"), os.path.join(tmp, "work"))
        os.makedirs(inp)
        case = {
            "id": "sc-001",
            "output_contract": {"deliverable": "可编辑 Markdown 稿件", "fact_source_map": None, "version_limits": None},
        }
        dump_json(case, os.path.join(inp, "case.json"))
        bootstrap_result(inp, out, work)
        rp = os.path.join(out, "result.json")
        r, _ = load_json_any(rp)
        assert isinstance(r, dict) and r.get("case_id") == "sc-001", "bootstrap case_id"
        rep["checks"].append("normal-bootstrap")

        index = {
            "case_id": "sc-001",
            "materials": [
                {
                    "material_id": "m1",
                    "claims": [{"claim_id": "c1", "locator": "notes.md#p1", "quote": "n=32"}],
                    "citations": [{"key": "ref1", "authors": "A", "year": 2020}],
                }
            ],
        }
        dump_json(index, os.path.join(work, "material_index.json"))
        draft = "# 摘要\n本研究样本量 n=32 [S:c1][C:ref1]。\n\n# 参考文献\n[C:ref1] A. 2020.\n"
        dp = os.path.join(out, "manuscript.md")
        Path(dp).write_text(draft, encoding="utf-8")
        plan = {"sections": [{"id": "abstract", "title": "摘要", "required": True}]}
        dump_json(plan, os.path.join(work, "plan.json"))
        r0, _ = load_json_any(rp)
        r0["deliverable"] = dp
        dump_json(r0, rp)
        ev = validate_evidence(dp, os.path.join(work, "material_index.json"), work_dir=work)
        chk = check_consistency(dp, os.path.join(work, "plan.json"), os.path.join(work, "material_index.json"),
                                work_dir=work, result_path=rp)
        assert ev.get("ok") and chk.get("ok"), "normal evidence/check"
        merged = merge_reports(rp, work)
        r2, _ = load_json_any(rp)
        assert r2.get("status") in STATUSES, "merged status"
        assert merged.get("status") == "complete", "normal merge -> complete"
        rep["checks"].append("normal-full-pipeline")

        # 2) 空目录
        e_in, e_out, e_work = (os.path.join(tmp, "e_in"), os.path.join(tmp, "e_out"), os.path.join(tmp, "e_work"))
        os.makedirs(e_in)
        bootstrap_result(e_in, e_out, e_work)
        r3, _ = load_json_any(os.path.join(e_out, "result.json"))
        assert r3.get("status") == "insufficient_evidence", "empty dir status"
        rep["checks"].append("empty-dir")

        # 3) 坏 JSON
        b_in, b_out, b_work = (os.path.join(tmp, "b_in"), os.path.join(tmp, "b_out"), os.path.join(tmp, "b_work"))
        os.makedirs(b_in)
        Path(os.path.join(b_in, "case.json")).write_text("{ not json", encoding="utf-8")
        bootstrap_result(b_in, b_out, b_work)
        r4, _ = load_json_any(os.path.join(b_out, "result.json"))
        assert r4.get("status") == "input_error", "bad JSON status"
        rep["checks"].append("bad-json")
    except Exception as exc:  # noqa: BLE001
        rep["ok"] = False
        rep["error"] = str(exc)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return rep
