# -*- coding: utf-8 -*-
"""合并与报告生成（仅标准库）。

输入：discover 得到的 articles、records、meta。
输出：合并明细、需讨论清单（可编辑）、证据映射、摘要统计。
确定性：所有排序按 id / 成员名，无随机性。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

DECISION_LABEL = {
    "include": "纳入", "exclude": "排除", "uncertain": "待定",
    "missing": "未记录", "unknown": "未识别",
}

# priority 越小越需要优先讨论；>5 表示无需讨论
STATUS_INFO = {
    "conflict": (1, "意见相反"),
    "uncertain_mix": (2, "一方待定、一方已有结论"),
    "missing": (3, "有成员未记录"),
    "uncertain": (4, "均待定"),
    "no_decisions": (5, "均未筛选"),
    "agree_include": (6, "一致纳入"),
    "agree_exclude": (7, "一致排除"),
    "unknown": (8, "判定无法识别"),
}


def classify(per_member: Dict[str, Dict[str, Any]], members: List[str]) -> tuple:
    """返回 (status, priority, label)。"""
    decs = [per_member[m]["decision"] for m in members]
    if all(d == "missing" for d in decs):
        return ("no_decisions",) + STATUS_INFO["no_decisions"]
    if any(d == "missing" for d in decs):
        decided = [d for d in decs if d != "missing"]
        if "include" in decided and "exclude" in decided:
            return "conflict", 1, "意见相反（且有成员未记录）"
        if "uncertain" in decided:
            return "uncertain_mix", 2, "一方待定、一方已有结论（且有成员未记录）"
        return "missing", 3, "有成员未记录"
    if "include" in decs and "exclude" in decs:
        return "conflict", 1, "意见相反"
    if "uncertain" in decs:
        if len(set(decs)) > 1:
            return "uncertain_mix", 2, "一方待定、一方已有结论"
        return "uncertain", 4, "均待定"
    if all(d == "include" for d in decs):
        return "agree_include", 6, "一致纳入"
    if all(d == "exclude" for d in decs):
        return "agree_exclude", 7, "一致排除"
    return "unknown", 8, "判定无法识别"


def reconcile(articles: List[Dict[str, Any]], records: List[Dict[str, Any]]):
    members = [r["member"] for r in records]
    idx = {a["id"]: a for a in articles if a.get("id")}
    all_ids = set(a["id"] for a in articles if a.get("id"))
    dec_by_member: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for r in records:
        d: Dict[str, Dict[str, Any]] = {}
        for dec in r["decisions"]:
            d[dec["article_id"]] = dec
            all_ids.add(dec["article_id"])
        dec_by_member[r["member"]] = d

    rows = []
    for aid in sorted(all_ids):
        art = idx.get(aid, {"id": aid, "title": "", "abstract": ""})
        per_member: Dict[str, Dict[str, Any]] = {}
        for m in members:
            dec = dec_by_member[m].get(aid)
            per_member[m] = dec if dec else {
                "article_id": aid, "decision": "missing", "raw": "", "reason": "",
                "locator": "", "quote": "", "file": "",
            }
        status, priority, label = classify(per_member, members)
        rows.append({
            "article": art, "members": per_member,
            "status": status, "priority": priority, "label": label,
        })
    return rows, members


def _cell(dec: Dict[str, Any]) -> str:
    label = DECISION_LABEL.get(dec["decision"], "未识别")
    if dec.get("reason"):
        reason = dec["reason"].replace("\n", " ").strip()
        if len(reason) > 80:
            reason = reason[:77] + "…"
        return "%s · %s" % (label, reason)
    return label


def _escape_md(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def _trunc(s: str, n: int) -> str:
    s = s.replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def build_reports(rows: List[Dict[str, Any]], members: List[str], meta: Dict[str, Any]):
    """返回 (merged_md, discussion_md, summary, evidence)。"""
    case_id = meta.get("case_id") or "未提供"
    title = meta.get("title") or ""
    need = [r for r in rows if r["priority"] <= 5]

    # 摘要统计
    counts = {k: 0 for k in STATUS_INFO}
    counts.update({"total_articles": len(rows), "discussion": len(need)})
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    # ---- 合并明细 ----
    head = "| 文献编号 | 标题 | 摘要（前 160 字） |" + "".join(
        " %s |" % _escape_md(m) for m in members) + " 状态 |"
    sep = "|---|" * (3 + len(members) + 1)
    lines = [
        "# 文献筛选合并结果",
        "",
        "- case_id：%s" % case_id,
        ("- 课题：%s" % title) if title else "- 课题：未提供",
        "- 筛选人：%s" % ("、".join(members) if members else "未发现"),
        "- 文献总数：%d；需讨论：%d" % (len(rows), len(need)),
        "",
        "## 合并明细",
        "",
        head, sep,
    ]
    for r in rows:
        a = r["article"]
        cells = ["", _escape_md(_trunc(a.get("title", ""), 60)),
                 _escape_md(_trunc(a.get("abstract", ""), 160))]
        for m in members:
            cells.append(_escape_md(_cell(r["members"][m])))
        cells.append(_escape_md(r["label"]))
        lines.append("| " + " | ".join([a["id"]] + cells[1:]) + " |")
    merged_md = "\n".join(lines) + "\n"

    # ---- 讨论清单（可编辑） ----
    dlines = [
        "# 分歧与讨论清单（可直接编辑）",
        "",
        "> 说明：仅列出需要讨论的文献。讨论后请把“最终决定”与“决定理由”补在每篇文献下方；",
        "> 保存本文件即可作为双方的共同决定记录与修订凭证。",
        "",
        "## 统计",
        "",
        "- 需讨论文献：%d 篇" % len(need),
        "- 意见相反：%d；一方待定：%d；有成员未记录：%d；均待定：%d；均未筛选：%d"
        % (counts.get("conflict", 0), counts.get("uncertain_mix", 0),
           counts.get("missing", 0), counts.get("uncertain", 0), counts.get("no_decisions", 0)),
        "",
        "## 需要讨论的文献",
        "",
    ]
    for r in need:
        a = r["article"]
        dlines.append("### %s．%s" % (a.get("id") or "?", _trunc(a.get("title", "（无标题）"), 60)))
        dlines.append("- 状态：%s" % r["label"])
        if a.get("abstract"):
            dlines.append("- 摘要：%s" % _trunc(a["abstract"], 240))
        for m in members:
            dec = r["members"][m]
            dlines.append("- **%s**：%s%s"
                         % (m, DECISION_LABEL.get(dec["decision"], "未识别"),
                            (" —— “%s”" % _trunc(dec["reason"], 200)) if dec.get("reason") else ""))
        dlines.append("- 最终决定（待填）：___")
        dlines.append("- 决定理由（待填）：___")
        dlines.append("")
    discussion_md = "\n".join(dlines) + "\n"

    # ---- 证据映射 ----
    evidence = {
        "case_id": case_id,
        "screened_by": members,
        "articles": [],
    }
    for r in rows:
        a = r["article"]
        item = {
            "id": a.get("id", ""),
            "title": a.get("title", ""),
            "abstract": a.get("abstract", ""),
            "status": r["status"],
            "label": r["label"],
            "decisions": {},
        }
        for m in members:
            dec = r["members"][m]
            item["decisions"][m] = {
                "decision": dec["decision"],
                "reason": dec.get("reason", ""),
                "locator": dec.get("locator", ""),
                "quote": dec.get("quote", ""),
                "file": dec.get("file", ""),
            }
        evidence["articles"].append(item)

    summary = {
        "total_articles": len(rows),
        "screened_by": members,
        "agree_include": counts.get("agree_include", 0),
        "agree_exclude": counts.get("agree_exclude", 0),
        "conflict": counts.get("conflict", 0),
        "uncertain_mix": counts.get("uncertain_mix", 0),
        "missing": counts.get("missing", 0),
        "uncertain": counts.get("uncertain", 0),
        "no_decisions": counts.get("no_decisions", 0),
        "unknown": counts.get("unknown", 0),
        "discussion_needed": len(need),
    }
    return merged_md, discussion_md, summary, evidence
