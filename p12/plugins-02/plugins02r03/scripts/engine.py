#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research-collab-handoff 核心引擎。

只依赖 Python 标准库。职责：
1. 发现并读取 /input 下的协作材料（case.json / task.md / materials 等）；
2. 识别协作场景：文献筛选合并、配图核对、一般交接；
3. 生成可打开、可编辑、可复核的产物，并产出证据溯源；
4. 全程确定性：固定排序、无随机数、异常降级不崩溃。

本模块不写 result.json（由 main.py 负责），只写产物文件与证据。
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import time

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB
TEXT_EXTENSIONS = {".json", ".jsonl", ".csv", ".tsv", ".md", ".txt", ".yaml", ".yml"}

# 场景信号词表（匹配前统一 normalize_key）
SCREEN_ID = [
    "article_id", "ref_id", "paper_id", "doc_id", "record_id", "recordid",
    "编号", "文献编号", "题录编号", "文献号", "title", "标题", "abstract", "摘要",
]
SCREEN_DECISION = [
    "include", "exclude", "decision", "screen", "eligible", "included", "excluded",
    "decision_a", "decision_b", "纳入", "排除", "留用", "筛选", "结论",
]
SCREEN_REASON = ["reason", "note", "rationale", "comment", "理由", "说明", "备注", "原因"]
FIGURE = [
    "figure", "fig", "panel", "source_image", "original_image", "crop", "region",
    "roi", "annotation", "annotate", "图", "原图", "裁剪", "配图", "显微", "切片",
    "图像", "标注",
]
REVIEWER_KEYS = ["reviewer", "researcher", "annotator", "who", "author", "by",
                 "审查人", "成员", "姓名", "标注人", "提出人"]

_INCLUDE = {"include", "included", "yes", "y", "1", "1.0", "true", "in",
            "eligible", "留", "纳入", "留用"}
_EXCLUDE = {"exclude", "excluded", "no", "n", "0", "0.0", "false", "out",
            "ineligible", "排除", "剔除"}


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #
def normalize_key(s):
    """小写并去掉非字母数字/汉字的字符，用于键名匹配。"""
    if s is None:
        return ""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", str(s).lower())


def utc_now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def relpath(path, root):
    try:
        return os.path.relpath(path, root).replace("\\", "/")
    except ValueError:
        return os.path.basename(path)


def quote(text, limit=300):
    """返回材料的逐字片段（截断时加省略号）。"""
    if text is None:
        return ""
    s = str(text).strip()
    if len(s) <= limit:
        return s
    return s[:limit] + "…"


def normalize_decision(value):
    raw = str(value or "").strip()
    t = raw.lower()
    if t in _INCLUDE:
        return "include"
    if t in _EXCLUDE:
        return "exclude"
    return "other"


# --------------------------------------------------------------------------- #
# 输入发现与解析
# --------------------------------------------------------------------------- #
def read_case_files(root, errors, degradations):
    """快速读取 case.json 与 task.md 的原始内容（用于提前落盘骨架）。"""
    case_doc = None
    task_text = None
    for name in ("case.json", "task.md"):
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        if size > MAX_FILE_BYTES:
            degradations.append("oversize_skipped:%s:%d" % (name, size))
            continue
        text, _enc = read_text(path, errors)
        if text is None:
            continue
        if name == "case.json":
            case_doc = parse_json_text(text, name, errors)
        else:
            task_text = text
    return case_doc, task_text


def read_text(path, errors):
    try:
        data = open(path, "rb").read()
    except Exception as exc:  # noqa: BLE001
        errors.append("read_failed:%s:%s" % (path, exc))
        return None, None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, ValueError):
            continue
    return data.decode("utf-8", errors="replace"), "utf-8-replace"


def parse_json_text(text, rel, errors):
    try:
        return json.loads(text)
    except Exception:
        # 退化为 JSONL 逐行解析
        records = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except Exception:
                pass
        if records:
            return records
        errors.append("json_parse_failed:%s" % rel)
        return None


def load_documents(root, errors, degradations):
    """扫描输入目录，返回可解析的文档列表。"""
    docs = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = relpath(full, root)
            ext = os.path.splitext(fn)[1].lower()
            if ext not in TEXT_EXTENSIONS:
                continue
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            if size > MAX_FILE_BYTES:
                degradations.append("oversize_skipped:%s:%d" % (rel, size))
                continue
            text, enc = read_text(full, errors)
            if text is None:
                degradations.append("unreadable_skipped:%s" % rel)
                continue
            doc = {
                "path": full,
                "rel": rel,
                "name": fn,
                "stem": os.path.splitext(fn)[0],
                "ext": ext,
                "text": text,
                "encoding": enc,
                "size": size,
            }
            doc["parsed"] = parse_document(doc, errors)
            docs.append(doc)
    return docs


def parse_document(doc, errors):
    ext = doc["ext"]
    text = doc["text"]
    if ext in (".json", ".jsonl"):
        data = parse_json_text(text, doc["rel"], errors)
        if data is not None:
            return {"kind": "json", "data": data}
        return {"kind": "text", "lines": text.splitlines()}
    if ext in (".csv", ".tsv"):
        return parse_csv_doc(text, doc["rel"], errors)
    return {"kind": "text", "lines": text.splitlines()}


def parse_csv_doc(text, rel, errors):
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;|")
    except Exception:
        dialect = csv.excel
    try:
        reader = csv.reader(io.StringIO(text), dialect)
        raw_rows = list(reader)
    except Exception as exc:  # noqa: BLE001
        errors.append("csv_parse_failed:%s:%s" % (rel, exc))
        return {"kind": "text", "lines": text.splitlines()}
    if not raw_rows:
        return {"kind": "table", "headers": [], "rows": []}
    headers = [str(h).strip() for h in raw_rows[0]]
    rows = []
    for r in raw_rows[1:]:
        if not r or all((c or "").strip() == "" for c in r):
            continue
        rows.append([(c or "").strip() if isinstance(c, str) else c for c in r])
    return {"kind": "table", "headers": headers, "rows": rows}


def walk_records(node, path, out):
    """递归收集 JSON 中所有 dict 节点（含父节点），带路径定位。"""
    if isinstance(node, list):
        for i, item in enumerate(node):
            walk_records(item, path + "[%d]" % i, out)
    elif isinstance(node, dict):
        out.append((path, node))
        for k, v in node.items():
            walk_records(v, path + "." + str(k), out)
    return out


def iter_records(doc):
    """把单个文档统一为 (行号或 None, row_dict, locator) 的记录流。"""
    p = doc.get("parsed") or {}
    kind = p.get("kind")
    if kind == "table":
        headers = p.get("headers", [])
        for i, r in enumerate(p.get("rows", [])):
            row = {}
            for j, h in enumerate(headers):
                val = r[j] if j < len(r) else ""
                row[str(h)] = "" if val is None else str(val).strip()
            yield i, row, "%s#L%d" % (doc["rel"], i + 2)
    elif kind == "json":
        pairs = walk_records(p.get("data"), "$", [])
        for path, dct in pairs:
            if isinstance(dct, dict):
                yield None, {str(k): v for k, v in dct.items()}, doc["rel"] + "|" + path


# --------------------------------------------------------------------------- #
# 场景识别
# --------------------------------------------------------------------------- #
def _key_matches(keys_norm, tokens):
    wanted = {normalize_key(t) for t in tokens}
    return [k for k in keys_norm if k in wanted]


def classify_scenario(docs):
    """返回 (scenario, focus_docs)。"""
    screen_docs = []
    figure_docs = []
    decision_sources = 0
    for d in docs:
        has_id = False
        has_decision = False
        has_figure = False
        local_decision_keys = set()
        for _idx, row, _loc in iter_records(d):
            nk = {normalize_key(k) for k in row.keys()}
            if not has_id and _key_matches(nk, SCREEN_ID):
                has_id = True
            decs = _key_matches(nk, SCREEN_DECISION)
            if decs:
                has_decision = True
                local_decision_keys.update(decs)
            if not has_figure and _key_matches(nk, FIGURE):
                has_figure = True
        if has_decision and has_id:
            screen_docs.append(d)
            decision_sources += len(local_decision_keys)
        elif has_figure:
            figure_docs.append(d)
    if screen_docs and (len(screen_docs) >= 2 or decision_sources >= 2):
        return "screening_merge", screen_docs
    if figure_docs:
        return "figure_verification", figure_docs
    if screen_docs:
        return "screening_merge", screen_docs
    return "general_handoff", []


# --------------------------------------------------------------------------- #
# 产物写入
# --------------------------------------------------------------------------- #
def write_text(outdir, name, content):
    path = os.path.join(outdir, name)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    return name


def write_json_file(outdir, name, obj):
    path = os.path.join(outdir, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return name


def write_csv_rows(outdir, name, headers, rows):
    path = os.path.join(outdir, name)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for r in rows:
            w.writerow(["" if c is None else c for c in r])
    return name


def _pick(nk, tokens):
    """在 nk(norm->orig) 里找第一个命中 token 的原始键名。"""
    for t in tokens:
        nc = normalize_key(t)
        if nc in nk:
            return nk[nc]
    return None


def _all_matching(keys, tokens):
    wanted = {normalize_key(t) for t in tokens}
    return [k for k in keys if normalize_key(k) in wanted]


def _derived_researcher(row, doc, locator):
    for k in row:
        if normalize_key(k) in {normalize_key(t) for t in REVIEWER_KEYS}:
            v = str(row.get(k) or "").strip()
            if v:
                return v
    # 无身份列时，用文件名主干作为研究者标识（如 researcher_a.csv → researcher_a）
    return doc["stem"] or "reviewer"


# --------------------------------------------------------------------------- #
# 场景 A：文献筛选合并
# --------------------------------------------------------------------------- #
def run_screening(docs, outdir, errors, degradations):
    records = []
    finals = {}
    evidence = []
    uncertainty = []
    for di, d in enumerate(docs):
        base_label = d["stem"] or ("reviewer_%d" % (di + 1))
        for idx, row, loc in iter_records(d):
            nk = {normalize_key(k): k for k in row.keys()}
            id_col = _pick(nk, SCREEN_ID)
            decision_cols = sorted(_all_matching(row.keys(), SCREEN_DECISION))
            reason_cols = _all_matching(row.keys(), SCREEN_REASON)
            title_col = _pick(nk, ["title", "标题"])
            abstract_col = _pick(nk, ["abstract", "摘要"])
            final_col = _pick(nk, ["final_decision", "finaldecision", "最终决定", "最终结论"])
            finalnote_col = _pick(nk, ["final_note", "finalnote", "最终说明", "决议说明"])
            if not decision_cols:
                continue
            article_key = _extract_id(row, id_col, idx, d)
            title = str(row.get(title_col, "") or "").strip() if title_col else ""
            abstract = str(row.get(abstract_col, "") or "").strip() if abstract_col else ""
            if final_col and row.get(final_col) not in (None, ""):
                finals[article_key] = {
                    "final_decision": str(row.get(final_col) or "").strip(),
                    "final_note": str(row.get(finalnote_col, "") or "").strip() if finalnote_col else "",
                    "source": d["rel"],
                }
            for dc in decision_cols:
                val = str(row.get(dc, "") or "").strip()
                if val == "":
                    continue
                reason = str(row.get(reason_cols[0], "") or "").strip() if reason_cols else ""
                researcher = _derived_researcher(row, d, loc)
                if len(decision_cols) > 1:
                    researcher = researcher + ":" + dc
                records.append({
                    "article_key": article_key,
                    "title": title,
                    "abstract": abstract,
                    "decision": val,
                    "decision_norm": normalize_decision(val),
                    "reason": reason,
                    "researcher": researcher,
                    "source": d["rel"],
                    "locator": "%s#%s@%d" % (d["rel"], dc, (idx + 1) if idx is not None else 0),
                })
                evidence.append({
                    "path": d["rel"],
                    "role": "screening_decision",
                    "locator": "%s#%s" % (d["rel"], dc),
                    "quote": quote("%s | %s" % (val, reason), 280),
                })
                if normalize_decision(val) == "other":
                    uncertainty.append({
                        "item": "无法归一化的筛选结论：%s" % val,
                        "locator": "%s#%s" % (d["rel"], dc),
                        "level": "decision_not_normalized",
                    })

    merged, order = _merge_records(records)
    for k, final in finals.items():
        if k in merged:
            merged[k]["final_decision"] = final["final_decision"]
            merged[k]["final_note"] = final["final_note"]

    researcher_names = sorted({r for m in merged.values() for r in m["researchers"]})
    headers = ["article_id", "title", "abstract"]
    for r in researcher_names:
        headers += [r + "_decision", r + "_reason"]
    headers += ["agreement", "final_decision", "final_note"]

    rows = []
    disagree_rows = []
    for k in order:
        m = merged[k]
        decisions = [m["researchers"][r]["decision_norm"] for r in researcher_names
                     if r in m["researchers"]]
        agree = "single_review"
        if len(decisions) >= 2:
            agree = "agree" if len(set(decisions)) == 1 else "disagree"
        row = [m["article_key"], m["title"], m["abstract"]]
        for r in researcher_names:
            rinfo = m["researchers"].get(r)
            row.append(rinfo["decision"] if rinfo else "")
            row.append(rinfo["reason"] if rinfo else "")
        row += [agree, m.get("final_decision", ""), m.get("final_note", "")]
        rows.append(row)
        if agree == "disagree":
            disagree_rows.append(m)

    deliv = {}
    deliv["merged_screening"] = write_csv_rows(outdir, "merged_screening.csv", headers, rows)
    if disagree_rows:
        dr = []
        for m in disagree_rows:
            dr.append([m["article_key"], m["title"], m["abstract"],
                       " | ".join("%s=%s" % (r, m["researchers"][r]["decision"]) for r in researcher_names if r in m["researchers"])])
        deliv["disagreements"] = write_csv_rows(outdir, "disagreements.csv",
                                                 ["article_id", "title", "abstract", "decisions"], dr)
        deliv["disagreement_notes"] = _write_disagreement_md(outdir, disagree_rows, researcher_names)
    deliv["screening_report"] = _write_screening_report(outdir, merged, order, researcher_names)
    pending = [
        {"item": "文献 %s 的筛选意见不一致，需人工确定最终决定" % m["article_key"],
         "reason": "两位研究者给出不同结论"} for m in disagree_rows
    ]
    if len(researcher_names) < 2:
        pending.append({
            "item": "仅识别到一位研究者的筛选结果，合并缺少对照",
            "reason": "需要第二位研究者的独立筛选记录",
        })
    return deliv, evidence, uncertainty, pending


def _extract_id(row, id_col, idx, doc):
    if id_col and id_col in row:
        v = str(row.get(id_col) or "").strip()
        if v:
            return v
    return "%s#%d" % (doc["stem"], (idx or 0) + 1)


def _merge_records(records):
    merged = {}
    order = []
    for rec in records:
        k = rec["article_key"]
        if k not in merged:
            merged[k] = {"article_key": k, "title": rec["title"], "abstract": rec["abstract"],
                         "researchers": {}, "sources": []}
            order.append(k)
        m = merged[k]
        if rec["title"] and not m["title"]:
            m["title"] = rec["title"]
        if rec["abstract"] and not m["abstract"]:
            m["abstract"] = rec["abstract"]
        m["researchers"][rec["researcher"]] = {
            "decision": rec["decision"], "decision_norm": rec["decision_norm"],
            "reason": rec["reason"], "source": rec["source"],
        }
        if rec["source"] not in m["sources"]:
            m["sources"].append(rec["source"])
    return merged, order


def _write_disagreement_md(outdir, disagree_rows, researcher_names):
    lines = ["# 文献筛选分歧清单", "",
             "以下文献两位研究者的结论不一致，需对照摘要与理由讨论后给出最终决定。", ""]
    for m in disagree_rows:
        lines.append("## 文献 %s" % m["article_key"])
        if m["title"]:
            lines.append("- 标题：%s" % m["title"])
        if m["abstract"]:
            lines.append("- 摘要：%s" % m["abstract"])
        for r in researcher_names:
            rinfo = m["researchers"].get(r)
            if rinfo:
                lines.append("- %s：%s（理由：%s）" % (r, rinfo["decision"], rinfo["reason"] or "无"))
        lines.append("- 最终决定：__待定__")
        lines.append("")
    return write_text(outdir, "disagreements.md", "\n".join(lines))


def _write_screening_report(outdir, merged, order, researcher_names):
    n_agree = n_disagree = n_single = 0
    for k in order:
        m = merged[k]
        decs = [m["researchers"][r]["decision_norm"] for r in researcher_names if r in m["researchers"]]
        if len(decs) <= 1:
            n_single += 1
        elif len(set(decs)) == 1:
            n_agree += 1
        else:
            n_disagree += 1
    lines = [
        "# 文献筛选合并报告", "",
        "- 文献总数：%d" % len(order),
        "- 意见一致：%d" % n_agree,
        "- 意见不一致（需讨论）：%d" % n_disagree,
        "- 仅单方评审：%d" % n_single,
        "- 评审者：%s" % ("、".join(researcher_names) if researcher_names else "未识别"),
        "",
        "合并明细见 `merged_screening.csv`；分歧清单见 `disagreements.csv` 与 `disagreements.md`。",
        "",
    ]
    return write_text(outdir, "screening_report.md", "\n".join(lines))


# --------------------------------------------------------------------------- #
# 场景 B：配图核对
# --------------------------------------------------------------------------- #
def run_figure(docs, outdir, errors, degradations):
    figures = {}
    order = []
    evidence = []
    uncertainty = []
    for di, d in enumerate(docs):
        for idx, row, loc in iter_records(d):
            nk = {normalize_key(k): k for k in row.keys()}
            fig_col = _pick(nk, ["figure", "fig", "figure_id", "figureid", "panel", "图", "图号"])
            caption_col = _pick(nk, ["caption", "label", "title", "标题", "图题", "说明"])
            src_col = _pick(nk, ["source_image", "original_image", "source", "原图", "源图", "切片", "图像", "image", "源文件"])
            crop_col = _pick(nk, ["crop", "region", "roi", "裁剪", "区域", "框选"])
            annot_col = _pick(nk, ["annotation", "annotate", "note", "批注", "标注", "备注", "意见"])
            if not (fig_col or src_col):
                continue
            fig_id = str(row.get(fig_col, "") or "").strip() if fig_col else ""
            if not fig_id:
                fig_id = "%s#%d" % (d["stem"], (idx or 0) + 1)
            if fig_id not in figures:
                figures[fig_id] = {"figure_id": fig_id, "caption": "", "source_image": "",
                                   "crop": None, "annotations": [], "sources": []}
                order.append(fig_id)
            f = figures[fig_id]
            caption = str(row.get(caption_col, "") or "").strip() if caption_col else ""
            if caption and not f["caption"]:
                f["caption"] = caption
            src = str(row.get(src_col, "") or "").strip() if src_col else ""
            if src:
                f["source_image"] = src
            region = parse_region(row.get(crop_col, "")) if crop_col else None
            if region is not None:
                f["crop"] = region
            annot = str(row.get(annot_col, "") or "").strip() if annot_col else ""
            if annot:
                author = _derived_researcher(row, d, loc)
                f["annotations"].append({"author": author, "text": annot, "source": d["rel"]})
            if d["rel"] not in f["sources"]:
                f["sources"].append(d["rel"])
            evidence.append({
                "path": d["rel"], "role": "figure_mapping",
                "locator": loc,
                "quote": quote(src or caption or annot, 280),
            })

    for fig_id in order:
        f = figures[fig_id]
        f["crop"] = format_region(f["crop"])
    deliv = {
        "figure_map": write_json_file(outdir, "figure_map.json",
                                      {"figures": [figures[k] for k in order]}),
        "figure_verification": _write_figure_md(outdir, [figures[k] for k in order]),
    }
    pending = [{"item": "图 %s 未关联原图，需制图者补充" % k, "reason": "缺少 source_image"}
               for k in order if not figures[k]["source_image"]]
    return deliv, evidence, uncertainty, pending


def parse_region(val):
    if val is None or val == "":
        return None
    if isinstance(val, dict):
        out = {}
        for k in ("x", "y", "w", "h", "width", "height", "left", "top"):
            if k in val:
                out[k] = val[k]
        return out or str(val)
    if isinstance(val, (list, tuple)):
        parts = [str(x) for x in val]
        if len(parts) == 4:
            return {"x": parts[0], "y": parts[1], "w": parts[2], "h": parts[3]}
        return list(parts)
    s = str(val).strip()
    m = dict(re.findall(r"(x|y|w|h|width|height|left|top)\s*[=:：]\s*(-?[0-9.]+)", s, re.I))
    if m:
        return m
    nums = [p for p in re.split(r"[,，\s]+", s) if re.match(r"^-?[0-9.]+$", p)]
    if len(nums) == 4:
        return {"x": nums[0], "y": nums[1], "w": nums[2], "h": nums[3]}
    return s


def format_region(region):
    if isinstance(region, dict):
        order = ["x", "y", "w", "h"]
        pairs = [(k, region[k]) for k in order if k in region]
        extra = [(k, region[k]) for k in sorted(region.keys()) if k not in order]
        return ", ".join("%s=%s" % (k, v) for k, v in (pairs + extra))
    return region


def _write_figure_md(outdir, figures):
    lines = ["# 配图核对记录", "",
             "下表逐图记录稿中配图与原图切片、裁剪区域的对应关系，供合作者核对。", ""]
    for f in figures:
        lines.append("## 图 %s" % f["figure_id"])
        if f["caption"]:
            lines.append("- 图题：%s" % f["caption"])
        lines.append("- 原图：%s" % (f["source_image"] or "（未关联）"))
        lines.append("- 裁剪区域：%s" % (f["crop"] or "（未标注）"))
        if f["annotations"]:
            lines.append("- 批注：")
            for a in f["annotations"]:
                lines.append("  - [%s] %s" % (a["author"], a["text"]))
        lines.append("")
    return write_text(outdir, "figure_verification.md", "\n".join(lines))


# --------------------------------------------------------------------------- #
# 场景 C：一般交接
# --------------------------------------------------------------------------- #
def run_general(docs, outdir, errors, degradations):
    manifest = []
    evidence = []
    for d in docs:
        n_records = sum(1 for _ in iter_records(d))
        kind = (d.get("parsed") or {}).get("kind", "unknown")
        manifest.append({"path": d["rel"], "kind": kind, "records": n_records,
                         "encoding": d.get("encoding"), "bytes": d.get("size")})
        evidence.append({"path": d["rel"], "role": "material",
                         "locator": "%s#L1" % d["rel"],
                         "quote": quote(d["text"], 240)})
    lines = ["# 科研协作材料交接报告", "", "## 材料清单", ""]
    for m in manifest:
        lines.append("- `%s`（%s，%d 条记录，%s）" % (m["path"], m["kind"], m["records"], m["encoding"]))
    lines += ["", "## 说明", "",
              "未识别出明确的文献筛选合并或配图核对场景；上述材料已按原始内容归档并给出证据溯源。",
              "若为协作交接材料，请由下一位成员在 `evidence_map.json` 的 locator 定位后继续处理。", ""]
    deliv = {
        "handoff_report": write_text(outdir, "handoff_report.md", "\n".join(lines)),
    }
    pending = [{"item": "未识别出明确的协作场景类型", "reason": "材料缺少筛选结论或配图字段，需人工确认"}]
    return deliv, evidence, [], pending


# --------------------------------------------------------------------------- #
# 统一入口
# --------------------------------------------------------------------------- #
def run_scenario(scenario, focus_docs, all_docs, outdir, errors, degradations):
    if scenario == "screening_merge":
        deliv, evidence, uncertainty, pending = run_screening(focus_docs, outdir, errors, degradations)
    elif scenario == "figure_verification":
        deliv, evidence, uncertainty, pending = run_figure(focus_docs, outdir, errors, degradations)
    else:
        deliv, evidence, uncertainty, pending = run_general(all_docs, outdir, errors, degradations)

    deliv["evidence_map"] = write_json_file(
        outdir, "evidence_map.json",
        {"scenario": scenario, "evidence": evidence,
         "uncertainty": uncertainty, "pending_human": pending},
    )
    return scenario, deliv, evidence, uncertainty, pending
