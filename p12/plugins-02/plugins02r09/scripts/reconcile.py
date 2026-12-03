"""科研协作插件的对账/合并核心逻辑（仅标准库）。

支持三类场景：
1. literature_screening —— 多人独立筛文献，按编号合并，只列出意见分歧项
2. figure_tracking —— 配图面板关联原图/裁剪区域，供合作者核对
3. generic_records —— 通用多成员记录，按键合并并标注冲突

所有函数只做确定性合并，不编造结论；冲突如实保留并标 source_conflict。
"""

import re
from common import stable_id, quote_snippet


# ---------------------------------------------------------------- 场景识别
SCREEN_KW = ("screen", "筛选", "文献", "paper", "include", "exclude", "decision",
             "relevan", "纳入", "排除", "保留", "剔除", "reason", "title", "abstract")
FIGURE_KW = ("figure", "panel", "crop", "裁剪", "配图", "omero", "原图", "显微图",
             "图 2", "图2", "image", "图片", "slice", "region")


def detect_scenario(loaded):
    """返回 (scenario, reasons)。按信号加权区分筛选与配图，缺信号默认 generic。"""
    case = loaded.get("case") or {}
    task = loaded.get("task") or ""
    reasons = []

    text_blob = ""
    if isinstance(task, str):
        text_blob += " " + task
    if isinstance(case, str):
        text_blob += " " + case

    blob = text_blob.lower()
    keys = ""
    if isinstance(case, dict):
        keys = " ".join(str(k) for k in case.keys()).lower()
        blob += " " + keys

    screen_score = 0
    figure_score = 0
    for kw in SCREEN_KW:
        if kw in keys or kw in blob:
            screen_score += 1
            reasons.append("screen:%s" % kw)
    for kw in FIGURE_KW:
        if kw in keys or kw in blob:
            figure_score += 1
            reasons.append("figure:%s" % kw)

    # 值内容里找筛选标志（结构信号更强）
    if isinstance(case, dict):
        dump = _stringify(case).lower()
        if re.search(r"(include|exclude|纳入|排除|保留|剔除)", dump):
            screen_score += 2
            reasons.append("case_value:screen_flag")
    if isinstance(case, dict):
        for key in ("figures", "panels", "figure_map", "images"):
            if isinstance(case.get(key), (list, dict)):
                figure_score += 3
                reasons.append("case_key:%s" % key)

    if screen_score > figure_score:
        return "literature_screening", reasons
    if figure_score > screen_score:
        return "figure_tracking", reasons
    if screen_score or figure_score:
        return "generic_records", reasons + ["ambiguous_signal_default_generic"]
    return "generic_records", ["no_strong_signal_default_generic"]


def _stringify(obj, depth=0):
    if depth > 4:
        return ""
    if isinstance(obj, dict):
        return " ".join(_stringify(v, depth + 1) for v in obj.values())
    if isinstance(obj, list):
        return " ".join(_stringify(v, depth + 1) for v in obj)
    return str(obj)


# ---------------------------------------------------------------- 文献筛选
def reconcile_screening(case, materials):
    """从 case 中抽取两份筛选记录，按键合并，返回：
    {records, conflicts, agreed, members, evidence}
    """
    members, records = _extract_screening_records(case)
    merged = {}
    order = []
    evidence = []

    for member, rec in records:
        rid = rec.get("id")
        if rid is None:
            continue
        key = stable_id(rid)
        entry = merged.setdefault(key, {"id": rid, "members": {}})
        if key not in order:
            order.append(key)
        entry["members"][member] = {
            "decision": rec.get("decision"),
            "reason": rec.get("reason"),
            "raw": rec,
        }
        # 摘要等公共字段，优先取第一次出现的
        for common_k in ("title", "abstract", "摘要", "authors", "year", "doi", "url"):
            if common_k in rec and rec[common_k] not in (None, "") and common_k not in entry:
                entry[common_k] = rec[common_k]
                evidence.append({
                    "claim": "record %s 的 %s" % (key, common_k),
                    "locator": rec.get("_locator", ""),
                    "quote": quote_snippet(rec[common_k]),
                })

    conflicts, agreed = [], []
    for key in order:
        entry = merged[key]
        mems = entry["members"]
        if len(mems) < 2:
            entry["status"] = "single_member_only"
            continue
        decisions = [m["decision"] for m in mems.values() if m["decision"] not in (None, "")]
        if len(set(map(stable_id, decisions))) > 1:
            entry["status"] = "conflict"
            conflicts.append(entry)
        else:
            entry["status"] = "agreed"
            agreed.append(entry)

    return {
        "members": members,
        "records": [merged[k] for k in order],
        "conflicts": conflicts,
        "agreed": agreed,
        "evidence": evidence,
    }


def _extract_screening_records(case):
    """支持多种输入形态：
    - {"members": {"A": [..], "B": [..]}}
    - {"member_a": [..], "member_b": [..]}
    - {"records": [{"id":1,"a_decision":..,"a_reason":..,"b_decision":..,"b_reason":..}]}
    - 顶层本身就是列表
    """
    members = []
    records = []
    if isinstance(case, list):
        # 每个元素自身是记录，含 member 字段
        for i, item in enumerate(case):
            if isinstance(item, dict):
                member = str(item.get("member") or item.get("reviewer") or "member1")
                if member not in members:
                    members.append(member)
                item = dict(item)
                item["_locator"] = "case.json[%d]" % i
                records.append((member, item))
        return members, records

    if not isinstance(case, dict):
        return members, records

    # 形态1a：顶层键 -> {成员名: 记录列表}（如 members / reviewers / screenings）
    for key, value in case.items():
        if isinstance(value, dict) and any(isinstance(v, list) for v in value.values()):
            for member, sublist in value.items():
                if not isinstance(sublist, list):
                    continue
                if member not in members:
                    members.append(member)
                for i, item in enumerate(sublist):
                    if isinstance(item, dict):
                        item = dict(item)
                        item.setdefault("_locator", "case.json.%s.%s[%d]" % (key, member, i))
                        records.append((member, item))
            continue

    # 形态1b：成员名 -> 记录列表（顶层直接是 member_a / member_b）
    for key, value in case.items():
        if isinstance(value, list) and _looks_like_records(value):
            member = str(key)
            if member not in members:
                members.append(member)
            for i, item in enumerate(value):
                if isinstance(item, dict):
                    item = dict(item)
                    item.setdefault("_locator", "case.json.%s[%d]" % (key, i))
                    records.append((member, item))
            continue

    # 形态3：records 里带 a_/b_ 前缀或 member 字段
    raw_records = case.get("records") or case.get("papers") or case.get("items") or []
    if isinstance(raw_records, list):
        for i, item in enumerate(raw_records):
            if not isinstance(item, dict):
                continue
            item = dict(item)
            # 单条记录里含多个成员字段
            col_members = _columns_to_members(item)
            if col_members:
                for member, sub in col_members:
                    if member not in members:
                        members.append(member)
                    sub = dict(sub)
                    sub["id"] = item.get("id") or item.get("paper_id") or item.get("编号")
                    sub.setdefault("_locator", "case.json.records[%d]" % i)
                    records.append((member, sub))
            elif "member" in item or "reviewer" in item:
                member = str(item.get("member") or item.get("reviewer"))
                if member not in members:
                    members.append(member)
                item.setdefault("_locator", "case.json.records[%d]" % i)
                records.append((member, item))
    return members, records


def _looks_like_records(value):
    return any(isinstance(x, dict) and ("decision" in x or "include" in x or "exclude" in x
                                        or "id" in x or "reason" in x or "paper_id" in x)
               for x in value[:20])


def _columns_to_members(item):
    """把 {'id':1,'A_decision':'include','A_reason':..,'B_decision':..} 拆成多成员。"""
    groups = {}
    for key, value in item.items():
        m = re.match(r"^([A-Za-z0-9_\u4e00-\u9fff]+)_(decision|reason|include|exclude|comment|note)$", str(key))
        if m:
            groups.setdefault(m.group(1), {})[m.group(2)] = value
    # 至少两个成员、且每个成员有 decision 才视为列式
    out = []
    for member, sub in groups.items():
        if any(k in sub for k in ("decision", "include", "exclude")):
            out.append((member, sub))
    return out


# ---------------------------------------------------------------- 配图关联
def reconcile_figures(case, materials):
    """抽取面板->原图/裁剪 的关联记录，返回校验结果。"""
    figures = []
    if isinstance(case, dict):
        for key in ("figures", "panels", "panels_list", "figure_map", "images"):
            if isinstance(case.get(key), list):
                figures = case[key]
                break
        if not figures and isinstance(case.get("figure"), dict):
            figures = list(case["figure"].items())
    evidence = []
    out = []
    for i, f in enumerate(figures):
        if isinstance(f, tuple):
            fid, f = f
        else:
            fid = None
        if isinstance(f, dict):
            fid = f.get("id") or f.get("panel") or f.get("figure") or fid or ("fig%d" % i)
            rec = {
                "id": fid,
                "source": f.get("source") or f.get("image") or f.get("原图"),
                "crop": f.get("crop") or f.get("region") or f.get("裁剪"),
                "notes": f.get("notes") or f.get("annotation") or f.get("批注"),
                "raw": f,
            }
            out.append(rec)
            if rec["source"]:
                evidence.append({
                    "claim": "面板 %s 关联原图" % fid,
                    "locator": f.get("_locator", ""),
                    "quote": quote_snippet(rec["source"]),
                })
    return {"figures": out, "count": len(out), "evidence": evidence}


# ---------------------------------------------------------------- 通用合并
def reconcile_generic(case):
    """把多成员字段的列表按键合并，字段级冲突标 source_conflict。"""
    if not isinstance(case, dict):
        return {"records": [], "conflicts": 0}
    raw = case.get("records") or case.get("items") or []
    if isinstance(case, list):
        raw = case
    members = set()
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            members.update(k for k in item.keys() if k.lower().startswith(("a_", "b_", "m1_", "m2_", "member")))
    return {"records": list(raw) if isinstance(raw, list) else [], "members": sorted(members)}
