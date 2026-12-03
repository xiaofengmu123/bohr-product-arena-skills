#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""协作对账与定稿（sci-research-collaboration 步骤 2 与 4）。

1. 读取 work/discovery.json，重新读取输入材料；
2. 按任务类型做确定性合并：
   - literature_screening：合并各成员的筛选记录，找出分歧文章；
   - figure_review：合并配图/裁剪记录，标出冲突标注；
   - generic_handoff：做键值对账与证据装配；
3. 写 work/reconciliation.json；
4. --finalize 时合并 work/analysis.json（模型增量结论），落盘
   /app/output/result.json 与可编辑 artifacts。

仅依赖 Python 标准库；确定性输出；可重复运行。
"""
import argparse
import csv
import datetime
import io
import json
import os
import re
import sys
import time
from pathlib import Path

from discover import read_text_bytes, load_json, write_json_atomic, now_iso, log

# ---------------------------------------------------------------------------
# 决策归一化
# ---------------------------------------------------------------------------
INCLUDE = {"include", "in", "yes", "y", "1", "true", "纳入", "留", "保留", "入选",
           "录用", "related", "relevant", "keep", "accept", "accepted", "通过"}
EXCLUDE = {"exclude", "out", "no", "n", "0", "false", "排除", "剔除", "弃", "不用",
           "不相关", "irrelevant", "remove", "reject", "rejected", "不通过"}
MAYBE = {"maybe", "uncertain", "unsure", "?", "不确定", "待议", "待定", "讨论",
         "borderline", "partial", "partially", "需讨论"}


def norm_decision(raw):
    if raw is None:
        return "unknown"
    s = str(raw).strip().lower()
    if s in INCLUDE:
        return "include"
    if s in EXCLUDE:
        return "exclude"
    if s in MAYBE:
        return "maybe"
    return "unknown"


def norm_id(raw):
    if raw is None:
        return None
    s = str(raw).strip()
    return s if s else None


def norm_text(raw):
    if raw is None:
        return ""
    return re.sub(r"\s+", " ", str(raw)).strip()


# ---------------------------------------------------------------------------
# 结构化记录解析（文献筛选 / 配图核对共用）
# ---------------------------------------------------------------------------
FIELD_ALIASES = {
    "article_id": ("article_id", "article-id", "articleid", "ref_id", "refid", "id",
                   "编号", "文献编号", "文献id", "paper_id", "pubmed_id", "doi"),
    "title": ("title", "标题", "文献", "paper", "citation"),
    "decision": ("decision", "verdict", "include", "exclude", "status", "判断",
                 "决定", "筛选结果", "纳入与否", "是否纳入", "result"),
    "reason": ("reason", "note", "notes", "comment", "rationale", "理由", "说明",
               "备注", "依据"),
    "reviewer": ("reviewer", "coder", "person", "rater", "annotator", "成员",
                 "筛选人", "作者", "author", "who", "contributor"),
    "panel": ("panel", "panel_id", "figure", "fig", "图", "图号", "图片"),
    "source": ("source", "source_image", "original", "原图", "源图", "file", "path"),
    "crop": ("crop", "region", "roi", "crop_region", "bbox", "框", "裁剪", "位置"),
    "annotation": ("annotation", "comment", "note", "批注", "疑问", "意见"),
}


def pick_value(d, aliases):
    if isinstance(d, dict):
        for a in aliases:
            if a in d and d[a] is not None and str(d[a]).strip() != "":
                return d[a]
    return None


# 记录型字段：顶层 dict 的某个值是 dict 时，至少含其中一个才视为一条协作记录
RECORDISH_KEYS = ("decision", "verdict", "include", "exclude", "status", "判断",
                  "决定", "title", "article_id", "ref_id", "reviewer", "coder",
                  "panel", "crop", "source", "annotation", "reason", "纳入")


def _looks_like_record(d):
    return any(k in d for k in RECORDISH_KEYS)


def parse_json_records(text):
    """返回 list[dict]，每个 dict 是一行记录（原始键保留）。"""
    obj = None
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return []
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        # 顶层可能是 {"records":[...]} 或 {article_id: {...}}
        for key in ("records", "rows", "items", "data", "entries", "筛选", "reviewers"):
            v = obj.get(key)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
        # dict keyed by article id / panel id：只保留像记录的 dict 值，
        # 排除 output_contract、participants 等元数据键
        rows = []
        for k, v in obj.items():
            if isinstance(v, dict) and _looks_like_record(v):
                v = dict(v)
                v.setdefault("__key", k)
                rows.append(v)
        return rows
    return []


def parse_csv_records(text):
    """CSV/TSV 解析，返回 list[dict]；要求至少两列，避免把普通文本当单列记录。"""
    rows = []
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    try:
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        fieldnames = reader.fieldnames or []
        if len(fieldnames) < 2:
            return []
        for row in reader:
            if row and any((v or "").strip() for v in row.values()):
                rows.append(row)
    except csv.Error:
        return []
    return rows


def parse_markdown_table(text):
    """解析 markdown 表格，返回 list[dict]。"""
    lines = text.splitlines()
    rows = []
    table = [ln for ln in lines if ln.strip().startswith("|")]
    if len(table) < 2:
        return rows
    header = [c.strip() for c in table[0].strip().strip("|").split("|")]
    if not header:
        return rows
    for ln in table[1:]:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
            continue
        if len(cells) != len(header):
            continue
        rows.append(dict(zip(header, cells)))
    return rows


def parse_records(text, source):
    """把一段文本解析成记录列表，逐条附 source。"""
    records = []
    for parser in (parse_json_records, parse_csv_records, parse_markdown_table):
        try:
            rows = parser(text)
        except Exception:
            rows = []
        for r in rows:
            if isinstance(r, dict):
                r = dict(r)
                r["__source"] = source
                records.append(r)
        if records:
            break
    return records


# ---------------------------------------------------------------------------
# 文献筛选合并
# ---------------------------------------------------------------------------
def build_screening(records):
    articles = {}
    order = []
    for r in records:
        article_id = norm_id(pick_value(r, FIELD_ALIASES["article_id"]))
        if article_id is None:
            article_id = norm_id(r.get("__key"))
        title = norm_text(pick_value(r, FIELD_ALIASES["title"]))
        decision = norm_decision(pick_value(r, FIELD_ALIASES["decision"]))
        reason = norm_text(pick_value(r, FIELD_ALIASES["reason"]))
        reviewer = norm_text(pick_value(r, FIELD_ALIASES["reviewer"])) or "reviewer_unknown"
        if article_id is None and title:
            article_id = title[:120]
        if article_id is None:
            continue
        entry = articles.setdefault(article_id, {
            "article_id": article_id,
            "title": title or None,
            "reviewers": [],
        })
        if entry["article_id"] not in order:
            order.append(entry["article_id"])
        entry["reviewers"].append({
            "reviewer": reviewer,
            "decision": decision,
            "reason": reason or None,
            "locator": r.get("__source"),
            "quote": reason or decision,
            "__record": {k: v for k, v in r.items() if not k.startswith("__")},
        })

    disagreements, consensus = [], []
    for aid in order:
        a = articles[aid]
        decs = {rv["decision"] for rv in a["reviewers"]}
        known = decs - {"unknown"}
        if len(a["reviewers"]) >= 2 and len(known) > 1:
            a["agreement"] = False
            a["final_decision"] = None
            disagreements.append(a)
        else:
            a["agreement"] = True
            a["final_decision"] = (known.pop() if len(known) == 1 else None)
            consensus.append(a)
    return {"articles": [articles[a] for a in order],
            "disagreements": disagreements,
            "consensus": consensus,
            "reviewer_count": len({rv["reviewer"] for a in articles.values() for rv in a["reviewers"]}),
            "n_articles": len(order)}


# ---------------------------------------------------------------------------
# 配图核对合并
# ---------------------------------------------------------------------------
def build_figure_review(records):
    panels, order = {}, []
    for r in records:
        panel = norm_id(pick_value(r, FIELD_ALIASES["panel"])) or norm_id(r.get("__key"))
        if panel is None:
            continue
        source = norm_text(pick_value(r, FIELD_ALIASES["source"]))
        crop = norm_text(pick_value(r, FIELD_ALIASES["crop"]))
        annotation = norm_text(pick_value(r, FIELD_ALIASES["annotation"]))
        reviewer = norm_text(pick_value(r, FIELD_ALIASES["reviewer"])) or "annotator_unknown"
        if panel not in panels:
            panels[panel] = {"panel": panel, "entries": []}
            order.append(panel)
        panels[panel]["entries"].append({
            "reviewer": reviewer, "source": source or None, "crop": crop or None,
            "annotation": annotation or None, "locator": r.get("__source"),
            "quote": annotation or crop or source,
        })
    results = []
    for p in order:
        ent = panels[p]["entries"]
        crops = {e["crop"] for e in ent if e["crop"]}
        sources = {e["source"] for e in ent if e["source"]}
        conflict = (len(crops) > 1) or (len(sources) > 1)
        results.append({"panel": p, "entries": ent, "conflict": conflict})
    return {"panels": results, "n_panels": len(order),
            "conflicts": [r for r in results if r["conflict"]]}


# ---------------------------------------------------------------------------
# 通用键值对账与证据装配
# ---------------------------------------------------------------------------
def extract_key_values(text, source):
    """提取 key: value 或 key=value 行，用于证据装配与跨文件冲突检测。"""
    out = []
    for ln in text.splitlines():
        m = re.match(r"^\s*[-*#]?\s*([\w\u4e00-\u9fff /_.:-]{1,60})\s*[:：=]\s*(.+?)\s*$", ln)
        if m and not ln.lstrip().startswith("http"):
            key = m.group(1).strip()
            val = m.group(2).strip()
            if key and val:
                out.append({"key": key, "value": val, "locator": source,
                            "quote": "%s: %s" % (key, val)})
    return out


def build_generic(materials):
    kv_all, by_key = [], {}
    for mat in materials:
        text = mat.get("text") or ""
        kvs = extract_key_values(text, mat["path"])
        for kv in kvs:
            kv_all.append(kv)
            by_key.setdefault(kv["key"], []).append(kv)
    conflicts = []
    for key, items in by_key.items():
        vals = {i["value"] for i in items}
        if len(items) >= 2 and len(vals) > 1:
            conflicts.append({"key": key, "values": sorted(vals),
                              "evidence": [{"locator": i["locator"], "quote": i["quote"]}
                                           for i in items], "source_conflict": True})
    return {"key_values": kv_all, "conflicts": conflicts,
            "n_files": len(materials), "n_kv": len(kv_all)}


# ---------------------------------------------------------------------------
# 证据验证
# ---------------------------------------------------------------------------
def load_material_texts(input_dir, files):
    mats = []
    root = Path(input_dir)
    for f in files:
        p = root / f["path"]
        if not p.exists():
            continue
        text, enc, err = read_text_bytes(p)
        mats.append({"path": f["path"], "text": text or "", "encoding": enc,
                     "error": err})
    return mats


def verify_evidence(evidence, materials_text):
    """逐条核验 quote 是否能在源文件中找到（空白归一化后子串匹配）。"""
    if not isinstance(evidence, list):
        return []
    by_path = {m["path"]: (m["text"] or "") for m in materials_text}
    out = []
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        loc = ev.get("locator") or ""
        quote = norm_text(ev.get("quote"))
        file_path = loc.split("#")[0].split(":")[0] if loc else ""
        hay = by_path.get(file_path)
        verified = False
        if hay is not None and quote:
            hay_norm = re.sub(r"\s+", " ", hay)
            verified = norm_text(quote) in hay_norm
        elif hay is None:
            verified = False
        out.append(dict(ev))
        out[-1]["verified"] = bool(verified)
        if not verified:
            out[-1]["_note"] = "quote_not_found_or_no_locator"
    return out


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def build_reconciliation(discovery, input_dir):
    task_type = discovery.get("task_type", "generic_handoff")
    files = discovery.get("files", [])
    materials = load_material_texts(input_dir, files)

    records = []
    for m in materials:
        if m.get("text"):
            records.extend(parse_records(m["text"], m["path"]))

    recon = {"task_type": task_type, "generated_at": now_iso(),
             "n_records": len(records), "warnings": []}
    if task_type == "literature_screening":
        recon["screening"] = build_screening(records)
    elif task_type == "figure_review":
        recon["figure_review"] = build_figure_review(records)
    else:
        recon["generic"] = build_generic(materials)

    if not records and task_type != "generic_handoff":
        recon["warnings"].append("未解析到结构化记录，已降级为证据装配模式。")
        recon["generic"] = build_generic(materials)
    return recon, materials


def load_analysis(work_dir):
    p = Path(work_dir) / "analysis.json"
    if not p.exists():
        return None
    obj, err = load_json(p)
    if obj is None:
        return {"__analysis_error__": err}
    return obj


def write_artifacts(out_dir, recon, result):
    art_dir = Path(out_dir) / "artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)
    artifacts = []

    # 1) 对账摘要 markdown
    md_lines = ["# 协作对账摘要", "", "task_type: %s" % recon.get("task_type"),
                "case_id: %s" % result.get("case_id"), ""]
    if recon.get("screening"):
        s = recon["screening"]
        md_lines += ["## 文献筛选对账", "",
                     "- 文献数：%d；筛选人：%d；分歧数：%d" % (
                         s["n_articles"], s["reviewer_count"], len(s["disagreements"])), ""]
        if s["disagreements"]:
            md_lines.append("### 需讨论的分歧文章")
            for a in s["disagreements"]:
                md_lines.append("")
                md_lines.append("- **%s** `%s`" % (a.get("title") or a["article_id"], a["article_id"]))
                for rv in a["reviewers"]:
                    md_lines.append("  - %s: %s%s" % (
                        rv["reviewer"], rv["decision"],
                        ("（" + rv["reason"] + "）") if rv["reason"] else ""))
        else:
            md_lines.append("无分歧文章。")
    if recon.get("figure_review"):
        fr = recon["figure_review"]
        md_lines += ["## 配图核对", "",
                     "- 图幅数：%d；冲突标注数：%d" % (fr["n_panels"], len(fr["conflicts"])), ""]
        for p in fr["conflicts"]:
            md_lines.append("### %s" % p["panel"])
            for e in p["entries"]:
                md_lines.append("- %s: source=%s crop=%s note=%s" % (
                    e["reviewer"], e["source"] or "-", e["crop"] or "-", e["annotation"] or "-"))
    if recon.get("generic"):
        g = recon["generic"]
        md_lines += ["## 证据装配", "",
                     "- 材料文件数：%d；键值对：%d；跨文件冲突：%d" % (
                         g["n_files"], g["n_kv"], len(g["conflicts"])), ""]
        if g["conflicts"]:
            md_lines.append("### 冲突（source_conflict）")
            for c in g["conflicts"]:
                md_lines.append("- `%s`: %s" % (c["key"], " | ".join(c["values"])))
    md_text = "\n".join(md_lines) + "\n"
    md_path = art_dir / "reconciliation.md"
    md_path.write_text(md_text, encoding="utf-8")
    artifacts.append({"path": "artifacts/reconciliation.md", "type": "md",
                      "description": "协作对账摘要（可编辑、可复核）"})

    # 2) 证据映射 JSON
    ev_path = art_dir / "evidence_map.json"
    write_json_atomic(ev_path, result.get("evidence_map", []))
    artifacts.append({"path": "artifacts/evidence_map.json", "type": "json",
                      "description": "证据映射（locator + quote + verified）"})

    return artifacts, md_text


def finalize(discovery, recon, materials, analysis, out_dir, work_dir, args):
    result_path = Path(out_dir) / "result.json"
    result = None
    if result_path.exists():
        result, err = load_json(result_path)
    if not isinstance(result, dict):
        result = {}
    result.setdefault("case_id", discovery.get("case_id"))
    result.setdefault("status", "partial")
    result.setdefault("task_type", discovery.get("task_type"))

    # 从确定性对账结果写入 disagreements / evidence_map 基础
    evidence = []
    disagreements = []
    if recon.get("screening"):
        for a in recon["screening"]["disagreements"]:
            item = {"id": a["article_id"], "type": "literature_disagreement",
                    "title": a.get("title"),
                    "reviewers": a["reviewers"],
                    "pending_human": True,
                    "note": "需两位成员讨论后给出最终决定。"}
            disagreements.append(item)
            for rv in a["reviewers"]:
                evidence.append({"locator": rv.get("locator"), "quote": rv.get("quote"),
                                 "claim": "%s 对 %s 的判断为 %s" % (
                                     rv["reviewer"], a["article_id"], rv["decision"])})
    if recon.get("figure_review"):
        for p in recon["figure_review"]["conflicts"]:
            disagreements.append({"id": p["panel"], "type": "figure_conflict",
                                  "entries": p["entries"], "pending_human": True,
                                  "note": "多位成员对同一图幅的裁剪区域/原图标注不一致。"})
            for e in p["entries"]:
                evidence.append({"locator": e.get("locator"), "quote": e.get("quote"),
                                 "claim": "%s 对 %s 的标注" % (e["reviewer"], p["panel"])})
    if recon.get("generic"):
        for c in recon["generic"]["conflicts"]:
            disagreements.append({"id": "key:" + c["key"], "type": "source_conflict",
                                  "key": c["key"], "values": c["values"],
                                  "evidence": c["evidence"],
                                  "note": "同一指标在不同来源中不一致，已记录，不隐藏。"})
            evidence.extend(c["evidence"])

    # 合并模型增量结论 analysis.json
    if isinstance(analysis, dict):
        for key in ("title", "summary", "task_type"):
            if analysis.get(key) is not None:
                result[key] = analysis[key]
        for key in ("uncertainty", "pending_human", "limitations", "decisions",
                    "contributions", "errors", "warnings", "degradations"):
            if isinstance(analysis.get(key), list):
                merged = list(result.get(key, [])) + analysis[key]
                result[key] = merged
        if isinstance(analysis.get("disagreements"), list):
            result["disagreements"] = list(result.get("disagreements", [])) + analysis["disagreements"]
        if isinstance(analysis.get("evidence_map"), list):
            evidence = evidence + analysis["evidence_map"]

    # 证据核验后写入
    verified_evidence = verify_evidence(evidence, materials)
    result["evidence_map"] = verified_evidence
    if disagreements:
        result["disagreements"] = disagreements
    result.setdefault("decisions", [])

    # 贡献记录兜底（从参与者推导，不编造具体内容）
    participants = discovery.get("participants", [])
    if participants and not result.get("contributions"):
        result["contributions"] = [
            {"name": p.get("name"), "role": None,
             "contribution": "见证据映射与对账记录；具体贡献以原始材料为准。",
             "pending_human": True} for p in participants]

    # 写 artifacts
    artifacts, md_text = write_artifacts(out_dir, recon, result)
    result["artifacts"] = artifacts

    # 状态判定
    has_evidence = bool(verified_evidence)
    has_disagree = bool(result.get("disagreements"))
    if not discovery.get("files"):
        result["status"] = "insufficient_evidence"
    elif analysis and isinstance(analysis, dict) and analysis.get("__analysis_error__"):
        result["status"] = "partial"
        result["degradations"].append("analysis.json 解析失败：" + str(analysis["__analysis_error__"]))
    elif has_evidence and result.get("decisions"):
        result["status"] = "ok"
    elif has_evidence or has_disagree:
        result["status"] = "partial"
    else:
        result["status"] = "partial"

    # 运行时与 change_log
    result.setdefault("runtime", {})
    result["runtime"].setdefault("started_at", now_iso())
    started = result["runtime"].get("started_at") or now_iso()
    try:
        started_dt = datetime.datetime.fromisoformat(started.replace("Z", "+00:00"))
        elapsed = (datetime.datetime.now(datetime.timezone.utc) - started_dt).total_seconds()
    except (ValueError, AttributeError):
        elapsed = result["runtime"].get("seconds", 0.0)
    result["runtime"]["seconds"] = round(max(0.0, float(elapsed)), 3)
    result["change_log"] = result.get("change_log", [])
    result["change_log"].append(log({"step": "reconcile",
                                     "action": "finalize" if args.finalize else "reconcile",
                                     "status": "done"}))
    if recon.get("warnings"):
        result["warnings"] = list(result.get("warnings", [])) + recon["warnings"]

    write_json_atomic(result_path, result)
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="协作对账与定稿")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--finalize", action="store_true",
                    help="合并 analysis.json 并生成最终 result.json 与 artifacts")
    args = ap.parse_args(argv)

    work_dir = Path(args.work)
    discovery_path = work_dir / "discovery.json"
    if not discovery_path.exists():
        print("缺少 discovery.json，请先运行 scripts/discover.py", file=sys.stderr)
        return 2
    discovery, err = load_json(discovery_path)
    if not isinstance(discovery, dict):
        print("discovery.json 解析失败：%s" % err, file=sys.stderr)
        return 2

    input_dir = discovery.get("input_dir") or args.input
    recon, materials = build_reconciliation(discovery, input_dir)
    write_json_atomic(work_dir / "reconciliation.json", recon)

    analysis = None
    if args.finalize:
        analysis = load_analysis(work_dir)
        result = finalize(discovery, recon, materials, analysis,
                          Path(args.output), work_dir, args)
    else:
        result = {"case_id": discovery.get("case_id")}

    summary = {
        "case_id": discovery.get("case_id"),
        "task_type": recon["task_type"],
        "n_records": recon["n_records"],
        "finalized": bool(args.finalize),
        "status": result.get("status") if args.finalize else "reconciled",
    }
    if recon.get("screening"):
        summary["n_disagreements"] = len(recon["screening"]["disagreements"])
    if recon.get("figure_review"):
        summary["n_conflicts"] = len(recon["figure_review"]["conflicts"])
    if recon.get("generic"):
        summary["n_kv_conflicts"] = len(recon["generic"]["conflicts"])
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
