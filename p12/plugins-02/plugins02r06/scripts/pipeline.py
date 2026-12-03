#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""科研协作合并 / 核验流水线（仅 Python 标准库）。

职责：
- 发现并解析 /input/ 下的原始材料；
- 识别协作场景（screening / figure / generic）；
- 合并或核验各成员记录，生成证据映射；
- 组装 result.json 负载。
"""
import csv
import io
import json
import os
import re
import time
from pathlib import Path

MAX_FILE_BYTES = 2 * 1024 * 1024
QUOTE_MAX = 240

# ---------------------------------------------------------------------------
# 读取与容错
# ---------------------------------------------------------------------------

def read_text(path):
    """按 utf-8-sig → utf-8 → gb18030 → latin-1 顺序容错解码。"""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def load_json(path):
    """返回 (obj, [errs])；坏 JSON 不抛异常。"""
    text = read_text(path)
    if text is None:
        return None, ["cannot read: %s" % path]
    text = text.lstrip("\ufeff").strip()
    if not text:
        return None, ["empty json: %s" % path]
    try:
        return json.loads(text), []
    except Exception as exc:  # noqa: BLE001
        return None, ["bad json %s: %s" % (path, exc)]


def _clean_cell(v):
    if v is None:
        return ""
    return str(v).strip()


def load_csv(path):
    """返回 (rows, [errs])；分隔符自动识别，失败退回逗号。"""
    text = read_text(path)
    if text is None:
        return None, ["cannot read csv: %s" % path]
    try:
        sample = text[:4096]
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        rows = [_clean_row(r) for r in csv.DictReader(io.StringIO(text), dialect=dialect)]
        if rows:
            return rows, []
    except Exception:
        pass
    try:
        rows = [_clean_row(r) for r in csv.DictReader(io.StringIO(text))]
        if rows:
            return rows, []
    except Exception as exc:  # noqa: BLE001
        return None, ["csv parse %s: %s" % (path, exc)]
    return None, ["no csv rows: %s" % path]


def _clean_row(r):
    return {k: _clean_cell(v) for k, v in r.items()}


def load_markdown_table(path):
    """解析 Markdown 管道表格；无表格返回 None。"""
    text = read_text(path)
    if text is None:
        return None, ["cannot read md: %s" % path]
    lines = [ln for ln in text.splitlines() if "|" in ln]
    if len(lines) < 2:
        return None, ["no markdown table: %s" % path]

    def cells(ln):
        return [c.strip() for c in ln.strip().strip("|").split("|")]

    header = cells(lines[0])
    start = 1
    if start < len(lines):
        sep = cells(lines[start])
        if sep and all(re.fullmatch(r":?-{1,}:?", c) for c in sep):
            start = 2
    rows = []
    for ln in lines[start:]:
        cs = cells(ln)
        if not cs or all(c == "" for c in cs):
            continue
        row = {}
        for i, h in enumerate(header):
            key = h if h else "col%d" % i
            row[key] = cs[i] if i < len(cs) else ""
        rows.append(row)
    return (rows or None), []


# ---------------------------------------------------------------------------
# 字段规范化
# ---------------------------------------------------------------------------

CANONICAL = {
    "id": ["id", "item_id", "article_id", "paper_id", "ref_id", "panel_id",
           "figure_id", "panel", "index", "no", "number", "编号", "文献编号",
           "序号", "图片编号", "图编号", "题号", "图号"],
    "title": ["title", "heading", "name", "panel_image", "panel_name",
              "image_name", "标题", "题目", "篇名", "小图", "图片"],
    "abstract": ["abstract", "summary", "摘要"],
    "decision": ["decision", "verdict", "judgement", "judgment", "screen_result",
                 "筛选结果", "结论", "决定", "判定", "裁决"],
    "reason": ["reason", "note", "comment", "rationale", "justification",
               "理由", "说明", "备注", "批注", "意见", "依据"],
    "source": ["source", "source_image", "original", "image_path",
               "original_path", "原图", "源图", "原图路径", "源图路径"],
    "crop": ["crop", "crop_box", "region", "bbox", "裁剪", "裁剪区域", "区域", "框选"],
    "annotation": ["annotation", "mark", "question", "issue", "标注", "疑问", "问题"],
}

_DECISION_MAP = {
    "include": "include", "纳入": "include", "留": "include", "是": "include",
    "yes": "include", "in": "include", "通过": "include",
    "exclude": "exclude", "排除": "exclude", "删": "exclude", "否": "exclude",
    "no": "exclude", "out": "exclude", "剔除": "exclude",
    "maybe": "maybe", "待议": "maybe", "不确定": "maybe", "存疑": "maybe",
    "review": "maybe", "讨论": "maybe",
}


def normalize_decision(value):
    v = _clean_cell(value).lower()
    return _DECISION_MAP.get(v, v or "")


def normalize_record(rec):
    """把原始单元格映射为规范字段；未识别字段原样保留。"""
    out = {}
    for k, v in rec.items():
        kl = _clean_cell(k)
        if kl.startswith("_"):
            # 内部字段（_quote/_row）原样保留，不做字符串清洗
            out[kl] = v
            continue
        lk = kl.lower()
        placed = False
        for canon, aliases in CANONICAL.items():
            if kl in aliases or lk in aliases:
                out[canon] = _clean_cell(v)
                placed = True
                break
        if not placed and kl:
            out.setdefault(kl, _clean_cell(v))
    if out.get("decision"):
        out["decision"] = normalize_decision(out["decision"])
    return out


# ---------------------------------------------------------------------------
# 材料发现与解析
# ---------------------------------------------------------------------------

def discover(input_dir):
    """递归扫描输入目录，返回 (files, [errs])。"""
    base = Path(input_dir)
    files = []
    errs = []
    if not base.exists():
        return files, ["input dir missing: %s" % input_dir]
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        rel = str(p.relative_to(base))
        if size > MAX_FILE_BYTES:
            errs.append("skipped oversized %s (%d bytes)" % (rel, size))
            continue
        files.append({"path": str(p), "rel": rel, "size": size})
    return files, errs


def classify_role(rel):
    name = Path(rel).name.lower()
    if name == "case.json":
        return "case_meta"
    if name == "task.md":
        return "task"
    if rel.lower().replace("\\", "/").startswith("materials"):
        return "materials"
    return "input"


def parse_records_file(path, rel):
    """返回 (records, [errs])；records 为带 _quote/_row 的 dict 列表。"""
    suffix = Path(path).suffix.lower()
    errs = []
    records = None
    if suffix == ".json":
        obj, errs = load_json(path)
        if isinstance(obj, list):
            records = obj
        elif isinstance(obj, dict):
            for k in ("records", "items", "entries", "results", "data", "rows"):
                if isinstance(obj.get(k), list):
                    records = obj[k]
                    break
    elif suffix in (".csv", ".tsv", ".txt"):
        records, errs = load_csv(path)
    elif suffix in (".md", ".markdown"):
        records, errs = load_markdown_table(path)

    if records is None:
        return None, errs
    out = []
    for i, r in enumerate(records):
        if not isinstance(r, dict):
            continue
        d = dict(r)
        try:
            q = json.dumps(r, ensure_ascii=False, sort_keys=True)
        except Exception:  # noqa: BLE001
            q = str(r)
        d["_quote"] = q[:QUOTE_MAX]
        d["_row"] = i + 1
        out.append(d)
    return out, errs


def read_metadata(input_dir):
    """读取 case.json / task.md 元数据。"""
    base = Path(input_dir)
    case_id = "unknown"
    contract = None
    task_path = None
    errs = []
    if base.exists():
        for p in sorted(base.iterdir()):
            if not p.is_file():
                continue
            if p.name.lower() == "case.json":
                obj, errs = load_json(str(p))
                if isinstance(obj, dict):
                    case_id = extract_case_id(obj) or case_id
                    contract = obj.get("output_contract")
                    if contract is not None and not isinstance(contract, dict):
                        contract = None
                        errs.append("output_contract is not an object; ignored")
            elif p.name.lower() == "task.md":
                task_path = str(p)
    return {"case_id": case_id, "contract": contract,
            "task_path": task_path, "errors": errs}


def extract_case_id(obj):
    for k in ("case_id", "id", "challenge_id", "challengeId", "armiId", "task_id"):
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)):
            return str(v)
    return None


# ---------------------------------------------------------------------------
# 场景识别与合并
# ---------------------------------------------------------------------------

def normalize_record_sets(record_sets):
    out = []
    for rs in record_sets:
        recs = []
        for r in rs["records"]:
            nr = normalize_record(r)
            if nr.get("id") or any(v for v in nr.values() if v):
                recs.append(nr)
        out.append(dict(rs, records=recs))
    return out


def detect_scenario(record_sets):
    nsets = normalize_record_sets(record_sets)
    keys = set()
    for rs in nsets:
        for r in rs["records"]:
            keys.update(r.keys())
    if keys & {"source", "crop", "panel"}:
        return "figure", nsets
    if "decision" in keys:
        return "screening", nsets
    names = " ".join(rs["name"].lower() for rs in nsets)
    if any(k in names for k in ("screen", "screener", "reviewer", "筛", "文献", "纳入", "排除")):
        return "screening", nsets
    if any(k in names for k in ("figure", "panel", "crop", "配图", "原图", "显微")):
        return "figure", nsets
    return "generic", nsets


def merge_record_sets(record_sets):
    """按 id 合并多份成员记录，返回有序合并表。"""
    merged = {}
    order = []
    for rs in record_sets:
        for i, rec in enumerate(rs["records"]):
            rid = rec.get("id") or "%s::row%d" % (rs["name"], rec.get("_row", i + 1))
            if rid not in merged:
                merged[rid] = {"id": rid, "title": rec.get("title", ""),
                               "abstract": rec.get("abstract", ""), "contrib": {}}
                order.append(rid)
            m = merged[rid]
            c = m["contrib"].setdefault(rs["name"], {})
            for field in ("decision", "reason", "title", "abstract", "source", "crop", "annotation"):
                v = rec.get(field)
                if v and field not in c:
                    c[field] = v
            c["locator"] = rs["locator_base"] + "::row%d" % (rec.get("_row", i + 1))
            c["quote"] = rec.get("_quote", "")
    for rid in order:
        m = merged[rid]
        contrib = m["contrib"]
        if len(contrib) < 2:
            m["agreement"] = "none"
            continue
        decs = [c.get("decision", "") for c in contrib.values()]
        nonempty = [d for d in decs if d]
        if not nonempty:
            m["agreement"] = "none"
        elif len(set(nonempty)) == 1 and len(nonempty) == len(decs):
            m["agreement"] = "agree"
        elif len(set(nonempty)) == 1:
            m["agreement"] = "partial"
        else:
            m["agreement"] = "conflict"
    return [merged[rid] for rid in order]


# ---------------------------------------------------------------------------
# 产物渲染
# ---------------------------------------------------------------------------

def _md_cell(v):
    return str(v).replace("|", "\\|").replace("\n", " ").strip()


def _write_text(output_dir, name, text):
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return name


def render_screening(merged, output_dir):
    agree = [m for m in merged if m["agreement"] == "agree"]
    conflict = [m for m in merged if m["agreement"] == "conflict"]
    pending = [m for m in merged if m["agreement"] in ("none", "partial")]
    contributors = sorted({n for m in merged for n in m["contrib"]})

    lines = []
    lines.append("# 文献筛选合并结果")
    lines.append("")
    lines.append("- 合计 %d 条；一致 %d 条；分歧 %d 条；待补 %d 条。" %
                 (len(merged), len(agree), len(conflict), len(pending)))
    lines.append("")

    if agree:
        lines.append("## 意见一致")
        lines.append("")
        lines.append("| 编号 | 标题 | 决策 | 理由 |")
        lines.append("| --- | --- | --- | --- |")
        for m in sorted(agree, key=lambda x: str(x["id"])):
            first = m["contrib"].get(contributors[0], {}) if contributors else {}
            lines.append("| %s | %s | %s | %s |" %
                         (_md_cell(m["id"]), _md_cell(m.get("title") or first.get("title") or ""),
                          _md_cell(first.get("decision", "")), _md_cell(first.get("reason", ""))))
        lines.append("")

    if conflict:
        lines.append("## 意见分歧（需讨论）")
        lines.append("")
        header = "| 编号 | 标题 |"
        for n in contributors:
            header += " %s 决策 | %s 理由 |" % (_md_cell(n), _md_cell(n))
        lines.append(header)
        lines.append("| --- | --- |" + " --- | --- |" * len(contributors))
        for m in sorted(conflict, key=lambda x: str(x["id"])):
            row = "| %s | %s |" % (_md_cell(m["id"]), _md_cell(m.get("title", "")))
            for n in contributors:
                c = m["contrib"].get(n, {})
                row += " %s | %s |" % (_md_cell(c.get("decision", "")), _md_cell(c.get("reason", "")))
            lines.append(row)
        lines.append("")

    if pending:
        lines.append("## 待补（仅一方记录）")
        lines.append("")
        lines.append("| 编号 | 标题 | 已有记录 | 缺失方 |")
        lines.append("| --- | --- | --- | --- |")
        for m in sorted(pending, key=lambda x: str(x["id"])):
            names = sorted(m["contrib"])
            first = m["contrib"].get(names[0], {}) if names else {}
            lines.append("| %s | %s | %s / %s | %s |" %
                         (_md_cell(m["id"]), _md_cell(m.get("title", "")),
                          _md_cell(first.get("decision", "")), _md_cell(first.get("reason", "")),
                          "；".join(sorted(set(contributors) - set(names)))))
        lines.append("")

    lines.append("## 最终决定（待人工填写）")
    lines.append("")
    lines.append("| 编号 | 最终决定 | 讨论备注 |")
    lines.append("| --- | --- | --- |")
    for m in sorted(merged, key=lambda x: str(x["id"])):
        lines.append("| %s |  |  |" % _md_cell(m["id"]))
    lines.append("")

    md_name = _write_text(output_dir, "merged_screening.md", "\n".join(lines) + "\n")

    records_out = []
    for m in sorted(merged, key=lambda x: str(x["id"])):
        records_out.append({
            "id": m["id"],
            "title": m.get("title", ""),
            "agreement": m["agreement"],
            "contributors": {n: {"decision": c.get("decision", ""), "reason": c.get("reason", "")}
                             for n, c in sorted(m["contrib"].items())},
            "final_decision": None,
        })
    json_name = _write_text(output_dir, "merged_records.json",
                            json.dumps(records_out, ensure_ascii=False, indent=2) + "\n")
    return {"primary": md_name, "extra": [json_name]}


def render_figure(record_sets, output_dir):
    records = []
    for rs in record_sets:
        for rec in rs["records"]:
            if not rec.get("id") and not any(v for v in rec.values() if v):
                continue
            records.append(rec)
    lines = ["# 配图核对清单", ""]
    lines.append("| 图号 | 小图 | 原图 | 裁剪区域 | 批注 | 核对状态 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    rows = []
    for rec in sorted(records, key=lambda r: str(r.get("id", ""))):
        lines.append("| %s | %s | %s | %s | %s | 待核对 |" %
                     (_md_cell(rec.get("id", "")), _md_cell(rec.get("title", "")),
                      _md_cell(rec.get("source", "")), _md_cell(rec.get("crop", "")),
                      _md_cell(rec.get("annotation", ""))))
        rows.append({"panel": rec.get("id", ""), "panel_image": rec.get("title", ""),
                     "source": rec.get("source", ""), "crop": rec.get("crop", ""),
                     "annotation": rec.get("annotation", ""), "checked": False})
    lines.append("")
    md_name = _write_text(output_dir, "figure_review.md", "\n".join(lines) + "\n")

    csv_path = os.path.join(output_dir, "figure_review.csv")
    if rows:
        fieldnames = ["panel", "panel_image", "source", "crop", "annotation", "checked"]
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    else:
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("panel,panel_image,source,crop,annotation,checked\n")
    return {"primary": md_name, "extra": ["figure_review.csv"]}


def render_generic(record_sets, output_dir, meta):
    lines = ["# 协作交接汇总", ""]
    lines.append("## 材料清单")
    lines.append("")
    lines.append("| 材料 | 角色 | 解析 |")
    lines.append("| --- | --- | --- |")
    for f in meta["files"]:
        lines.append("| %s | %s | %s |" %
                     (_md_cell(f["rel"]), _md_cell(meta.get("role", {}).get(f["rel"], "input")),
                      _md_cell("parsed" if meta.get("parsed", {}).get(f["rel"]) else "raw")))
    lines.append("")
    if record_sets:
        lines.append("## 成员记录")
        lines.append("")
        for rs in record_sets:
            lines.append("### %s" % _md_cell(rs["name"]))
            lines.append("")
            lines.append("- 记录数：%d" % len(rs["records"]))
            lines.append("")
    lines.append("## 缺口与待办")
    lines.append("")
    lines.append("- 未识别到可合并的决策字段或配图关联字段；请在 /app/output/result.json 的 pending_human 中补充。")
    lines.append("")
    md_name = _write_text(output_dir, "handoff_summary.md", "\n".join(lines) + "\n")
    return {"primary": md_name, "extra": []}


# ---------------------------------------------------------------------------
# 证据映射与结果组装
# ---------------------------------------------------------------------------

def build_evidence(merged, scenario):
    ev = []
    if scenario == "screening":
        for m in merged:
            if m["agreement"] == "conflict":
                locs = "; ".join(c.get("locator", "") for c in m["contrib"].values())
                quotes = " | ".join("%s: %s / %s" % (n, c.get("decision", ""), c.get("reason", ""))
                                    for n, c in sorted(m["contrib"].items()))
                ev.append({"claim": "记录 %s 在不同成员之间存在决策分歧" % m["id"],
                           "locator": locs, "quote": quotes})
    elif scenario == "figure":
        pass  # 配图关联逐条写入主产物表格，本身即证据
    return ev


def run(input_dir, output_dir, work_dir, skeleton_only=False, t0=None):
    if t0 is None:
        t0 = time.time()
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    meta = read_metadata(input_dir)
    case_id = meta["case_id"]
    contract = meta["contract"]

    def now():
        return round(time.time() - t0, 3)

    # 1) 先落骨架
    skeleton = {}
    if isinstance(contract, dict):
        for k in contract.keys():
            skeleton[k] = contract.get(k)
    else:
        skeleton["output_contract"] = None
    skeleton.update({
        "case_id": case_id,
        "status": "insufficient_evidence",
        "artifacts": {"primary": None},
        "evidence_map": [],
        "sources": [],
        "uncertainty": ["骨架先于分析落盘，等待后续增量完善。"],
        "pending_human": [],
        "errors": list(meta["errors"]),
        "degradations": [],
        "change_log": [{"step": "skeleton", "time": now(),
                        "note": "前 3 分钟内写入合法结果骨架"}],
        "runtime": now(),
    })
    if skeleton_only:
        return skeleton

    change_log = list(skeleton["change_log"])
    errors = list(meta["errors"])
    degradations = []
    uncertainty = []

    # 2) 发现与解析
    files, discover_errs = discover(input_dir)
    errors.extend(discover_errs)
    change_log.append({"step": "discover", "time": now(),
                       "note": "发现 %d 个输入文件" % len(files)})

    sources = []
    roles = {}
    parsed_flags = {}
    record_sets = []
    for f in files:
        rel = f["rel"]
        role = classify_role(rel)
        roles[rel] = role
        sources.append({"path": rel, "bytes": f["size"], "role": role})
        if role in ("case_meta", "task"):
            parsed_flags[rel] = False
            continue
        recs, errs = parse_records_file(f["path"], rel)
        errors.extend(errs)
        if recs:
            record_sets.append({"name": Path(rel).stem, "records": recs,
                                "locator_base": rel})
            parsed_flags[rel] = True
        else:
            parsed_flags[rel] = False
            if not errs:
                degradations.append("%s: 未解析出表格/记录" % rel)

    change_log.append({"step": "parse", "time": now(),
                       "note": "解析出 %d 组记录" % len(record_sets)})

    # 3) 场景识别与处理
    scenario, nsets = detect_scenario(record_sets)
    change_log.append({"step": "detect", "time": now(), "note": "scenario=%s" % scenario})

    if scenario == "screening" and len(nsets) >= 1:
        merged = merge_record_sets(nsets)
        artifacts = render_screening(merged, output_dir)
        evidence = build_evidence(merged, "screening")
        contrib_count = len({n for m in merged for n in m["contrib"]})
        pending = [{"item": m["id"], "why": "缺少另一成员的决策"}
                   for m in merged if m["agreement"] in ("none", "partial")]
        n_conflict = sum(1 for m in merged if m["agreement"] == "conflict")
        if contrib_count < 2:
            status = "partial"
            uncertainty.append("仅一位成员留有记录，已标记 pending_human。")
        elif pending:
            status = "partial"
            uncertainty.append("%d 条记录缺少另一成员的决策，已标记 pending_human。" % len(pending))
        else:
            status = "ok"
        if n_conflict:
            uncertainty.append("存在 %d 条决策分歧，需人工讨论后填写最终决定。" % n_conflict)
    elif scenario == "figure" and len(nsets) >= 1:
        artifacts = render_figure(nsets, output_dir)
        evidence = []
        status = "ok"
        pending = []
        uncertainty.append("配图与原始图像/裁剪区域已并列，核对状态需人工勾选。")
    else:
        artifacts = render_generic(nsets, output_dir, {"files": files, "role": roles, "parsed": parsed_flags})
        evidence = []
        if record_sets:
            status = "partial"
            uncertainty.append("存在材料但未识别出可自动合并的协作结构，已输出交接汇总。")
        else:
            status = "insufficient_evidence"
            uncertainty.append("未发现可解析的成员记录；不编造任何结论。")
        pending = [{"item": "scenario", "why": "无法自动确定协作场景，需人工确认"}]

    # 4) 组装最终结果
    result = {}
    if isinstance(contract, dict):
        for k in contract.keys():
            result[k] = contract.get(k)
    else:
        result["output_contract"] = None
    result.update({
        "case_id": case_id,
        "status": status,
        "artifacts": artifacts,
        "evidence_map": evidence,
        "sources": sources,
        "uncertainty": uncertainty,
        "pending_human": pending,
        "errors": errors,
        "degradations": degradations,
        "change_log": change_log + [{"step": "finalize", "time": now(),
                                     "note": "status=%s" % status}],
        "runtime": now(),
    })
    return result


def build_skeleton(case_id, contract, t0):
    """独立骨架构造（供 main 直接调用）。"""
    result = {}
    if isinstance(contract, dict):
        for k in contract.keys():
            result[k] = contract.get(k)
    else:
        result["output_contract"] = None
    result.update({
        "case_id": case_id,
        "status": "insufficient_evidence",
        "artifacts": {"primary": None},
        "evidence_map": [],
        "sources": [],
        "uncertainty": ["骨架先于分析落盘，等待后续增量完善。"],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"step": "skeleton", "time": round(time.time() - t0, 3),
                        "note": "前 3 分钟内写入合法结果骨架"}],
        "runtime": round(time.time() - t0, 3),
    })
    return result
