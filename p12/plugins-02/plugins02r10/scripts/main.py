# -*- coding: utf-8 -*-
"""科研协作插件生成 Skill 的主流程。

职责（按时间预算分层，脚本只做确定性工作，判断类工作留给模型）：
    1. 先落盘一版合法 result.json 骨架（status=partial），异常也能兜底；
    2. 发现输入、解析 case.json/task.md/材料；
    3. 识别协作模式（筛选合并 / 图件核对 / 材料交接）；
    4. 生成可安装的 DSH 插件包并跑通其 process.py；
    5. 产出协作产物 artifact.md、证据映射 evidence_map.json，收敛 result.json。

用法：
    python3 -B scripts/main.py --help
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work
    python3 -B scripts/main.py ... --skeleton-only   # 只写骨架（前 3 分钟必须完成）
    python3 -B scripts/main.py ... --finalize        # 不重建骨架，重跑插件与证据并收敛
仅依赖标准库。同一输入重复运行结果一致。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from io_utils import (
    Material, read_text_safe, load_json_safe, iter_input_files, find_case_id,
    find_output_contract, find_items, echo_contract, fill_contract_values,
    locate_and_quote, canonical_decision, kebab, plugin_name, now_iso,
)
from plugin_scaffold import build_plugin, PATTERNS, PATTERN_LABEL

RESERVED_KEYS = {
    "case_id", "status", "outputs", "sources", "uncertainty", "change_log",
    "errors", "degradations", "runtime",
}

PATTERN_KEYWORDS = {
    "screening_merge": ["筛选", "留", "排除", "纳入", "include", "exclude",
                        "决策", "分歧", "不一致", "文献编号", "综述", "标题", "摘要"],
    "figure_review": ["图", "原图", "裁剪", "crop", "标注", "批注", "figure",
                      "omero", "切片", "显微", "区域"],
    "handoff": ["交接", "接力", "传递", "协作", "handoff", "collaborat",
                "先后", "共享目录"],
}


def parse_args(argv):
    ap = argparse.ArgumentParser(
        description="科研协作插件生成：输入案例 -> DSH 插件包 + 协作产物 + result.json")
    ap.add_argument("--input", default="/input", help="输入目录，缺省 /input")
    ap.add_argument("--output", default="/app/output", help="产物目录，缺省 /app/output")
    ap.add_argument("--work", default="/app/work", help="工作目录，缺省 /app/work")
    ap.add_argument("--skeleton-only", action="store_true", help="只写 result.json 骨架")
    ap.add_argument("--finalize", action="store_true", help="跳过骨架与插件生成，重跑并收敛")
    return ap.parse_args(argv)


def read_all_inputs(input_dir):
    """返回 (case_data, case_errs, task_mat, materials) 。"""
    root = Path(input_dir)
    case_path = root / "case.json"
    task_path = root / "task.md"
    case_data, case_errs = load_json_safe(case_path)
    task_mat = read_text_safe(task_path)
    materials = [read_text_safe(p) for p in iter_input_files(input_dir)
                 if p.name not in {"case.json", "task.md"}]
    return case_data, case_errs, task_mat, materials


def detect_pattern(case_data, task_mat, materials):
    corpus = []
    if case_data is not None:
        corpus.append(json.dumps(case_data, ensure_ascii=False))
    if task_mat.ok():
        corpus.append(task_mat.text)
    for m in materials:
        if m.ok():
            corpus.append(m.text)
    text = "\n".join(corpus).lower()
    scores = {}
    for pattern, kws in PATTERN_KEYWORDS.items():
        scores[pattern] = sum(text.count(k.lower()) for k in kws)
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return "handoff", "", 0
    top_kw = max(PATTERN_KEYWORDS[best], key=lambda k: text.count(k.lower()))
    return best, top_kw, scores[best]


def _first_of(item, keys):
    if not isinstance(item, dict):
        return None
    for k in keys:
        if k in item and item[k] not in (None, ""):
            return item[k]
    return None


def _is_decision_key(k):
    kl = str(k).lower()
    return any(t in kl for t in ("decision", "决策", "结论", "判定", "判断", "留", "排除", "include", "exclude"))


def _is_reason_key(k):
    kl = str(k).lower()
    return any(t in kl for t in ("reason", "理由", "note", "备注", "说明"))


def _party_prefix(k):
    """从 'A_decision'/'筛选者A决策' 之类的键名里取成员前缀。"""
    kl = str(k).lower()
    for sep in ("decision", "决策", "结论", "判定", "判断", "include", "exclude"):
        if sep in kl:
            kl = kl.split(sep)[0]
    return kl.strip("_ -:：") or "成员"


def _reason_for(item, prefix):
    """找与成员前缀匹配的理由，退而求其次取任意理由键。"""
    if prefix and prefix != "成员":
        for k, v in item.items():
            if _is_reason_key(k) and prefix.lower() in str(k).lower():
                return str(v)
    for k, v in item.items():
        if _is_reason_key(k):
            return str(v)
    return ""


def normalize_screening(items):
    """把自由结构的记录归一到 {key,title,decisions:[{party,decision,reason}]}。"""
    canonical = []
    degradations = []
    for it in items or []:
        if isinstance(it, dict) and isinstance(it.get("decisions"), list):
            canonical.append(it)
            continue
        if not isinstance(it, dict):
            degradations.append("screening record not a dict: %s" % str(it)[:60])
            continue
        key = _first_of(it, ("key", "id", "编号", "文献编号", "article_id", "ref", "doi"))
        title = _first_of(it, ("title", "标题", "题名"))
        decisions = []
        decision_keys = [k for k in it if _is_decision_key(k) and not _is_reason_key(k)]
        for dk in decision_keys:
            dec = canonical_decision(it[dk])
            if dec is None:
                continue
            party = _party_prefix(dk)
            decisions.append({"party": party, "decision": dec, "reason": _reason_for(it, party)})
        if not decisions and ("decision" in it or "决策" in it or "结论" in it):
            raw = _first_of(it, ("decision", "决策", "结论"))
            dec = canonical_decision(raw)
            if dec:
                decisions.append({"party": "成员", "decision": dec, "reason": _reason_for(it, "")})
        if decisions:
            canonical.append({"key": key, "title": title, "decisions": decisions})
        else:
            canonical.append({"key": key, "title": title, "raw": it, "decisions": []})
            degradations.append("screening record not fully parsed: %s" % (key or str(it)[:60]))
    return canonical, degradations


def normalize_figure(items):
    canonical = []
    degradations = []
    for it in items or []:
        if not isinstance(it, dict):
            degradations.append("figure record not a dict: %s" % str(it)[:60])
            continue
        key = _first_of(it, ("key", "figure", "图", "id", "编号"))
        crop = it.get("crop") or it.get("裁剪") or {}
        canonical.append({
            "key": key,
            "manuscript_ref": _first_of(it, ("manuscript_ref", "figure_file", "稿中图", "配图")),
            "source_image": _first_of(it, ("source_image", "original", "原图", "切片")),
            "crop": crop if isinstance(crop, dict) else {},
            "annotations": it.get("annotations") if isinstance(it.get("annotations"), list) else [],
        })
    return canonical, degradations


def normalize_handoff(items):
    canonical = []
    degradations = []
    for it in items or []:
        if not isinstance(it, dict):
            degradations.append("handoff record not a dict: %s" % str(it)[:60])
            continue
        canonical.append({
            "key": _first_of(it, ("key", "id", "编号")),
            "artifact": _first_of(it, ("artifact", "item", "交接物", "材料")),
            "from": _first_of(it, ("from", "owner", "发起人", "来源")),
            "to": _first_of(it, ("to", "next", "接手人", "去向")),
            "note": _first_of(it, ("note", "comment", "说明", "备注")),
        })
    return canonical, degradations


def load_items_from_materials(materials):
    """从 materials/ 的 JSON/CSV/TSV 文件里提取条目列表。"""
    import csv
    import io
    items = []
    for m in materials:
        if not m.ok():
            continue
        p = Path(m.path)
        if p.suffix.lower() == ".json":
            try:
                data = json.loads(m.text)
            except json.JSONDecodeError:
                continue
            found = find_items(data)
            if found:
                items.extend(found)
        elif p.suffix.lower() in {".csv", ".tsv"}:
            delim = "\t" if p.suffix.lower() == ".tsv" else ","
            try:
                reader = csv.DictReader(io.StringIO(m.text), delimiter=delim)
                for row in reader:
                    items.append(dict(row))
            except csv.Error:
                continue
    return items


def normalize_items(pattern, case_data, materials):
    items = find_items(case_data)
    if items is None:
        items = load_items_from_materials(materials)
    items = items or []
    if pattern == "screening_merge":
        return normalize_screening(items)
    if pattern == "figure_review":
        return normalize_figure(items)
    return normalize_handoff(items)


def collect_corpus(case_data, task_mat, materials):
    """返回 (rel_path -> text) 语料，用于证据逐字引用。"""
    corpus = {}
    if task_mat.ok():
        corpus["task.md"] = task_mat.text
    if case_data is not None:
        corpus["case.json"] = json.dumps(case_data, ensure_ascii=False, indent=2)
    for m in materials:
        if m.ok():
            rel = str(Path(m.path).relative_to(Path(m.path).anchor or ".")).replace("\\", "/")
            corpus[rel] = m.text
    return corpus


def build_evidence(case_id, pattern, top_kw, corpus, normalized, degradations):
    sources = []
    # 1) case_id 来源
    for rel, text in corpus.items():
        if case_id and case_id in text:
            loc, q = locate_and_quote(text, case_id, rel)
            if loc:
                sources.append({"id": "case_id", "locator": loc, "quote": q})
                break
    # 2) 模式判断证据
    if top_kw:
        for rel, text in corpus.items():
            if top_kw.lower() in text.lower():
                idx = text.lower().find(top_kw.lower())
                loc, q = locate_and_quote(text, text[idx:idx + len(top_kw)], rel)
                if loc:
                    sources.append({"id": "pattern", "value": pattern, "locator": loc, "quote": q})
                    break
    # 3) 每条归一化条目的证据
    for it in normalized:
        needle = None
        if it.get("key"):
            needle = str(it["key"])
        elif it.get("title"):
            needle = str(it["title"])
        if needle:
            for rel, text in corpus.items():
                loc, q = locate_and_quote(text, needle, rel)
                if loc:
                    sources.append({"id": "item", "key": str(it.get("key")),
                                    "locator": loc, "quote": q})
                    break
    return sources


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def skeleton_result(case_id, contract_echo, input_dir, output_dir, started, notes=None):
    body = {"case_id": case_id, "status": "partial", "outputs": {},
            "sources": [], "uncertainty": [], "change_log": [],
            "errors": [], "degradations": [], "runtime": {
                "started_at": started, "input_dir": str(input_dir),
                "output_dir": str(output_dir)}}
    for k, v in contract_echo.items():
        if k in RESERVED_KEYS:
            continue
        body[k] = v
    body["change_log"].append({"at": started, "action": "skeleton_written",
                               "note": notes or ""})
    return body


def run_plugin_process(output_dir, work_dir):
    """运行生成的插件 process.py，返回 (summary, plugin_errs)。"""
    normalized = Path(output_dir) / "plugin" / "input_normalized.json"
    cmd = [sys.executable, "-B", "scripts/process.py",
           "--input", str(normalized), "--output", str(output_dir)]
    try:
        proc = subprocess.run(cmd, cwd=str(Path(output_dir) / "plugin"),
                              capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, ["process.py run failed: %s" % exc]
    if proc.returncode != 0:
        return None, ["process.py exit %d: %s" % (proc.returncode, proc.stderr.strip()[:300])]
    res_path = Path(output_dir) / "plugin_result.json"
    if res_path.exists():
        try:
            return json.loads(res_path.read_text(encoding="utf-8")), []
        except json.JSONDecodeError as exc:
            return None, ["plugin_result.json bad: %s" % exc]
    return None, ["plugin_result.json missing"]


def run_full(args):
    started = now_iso()
    input_dir, output_dir, work_dir = (Path(args.input), Path(args.output), Path(args.work))
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    case_data, case_errs, task_mat, materials = read_all_inputs(input_dir)
    case_id = find_case_id(case_data) if case_data is not None else None
    contract = find_output_contract(case_data) if case_data is not None else None
    contract_echo = echo_contract(contract)

    # 关键：先落盘骨架，异常也有合法产物。
    skel = skeleton_result(case_id, contract_echo, input_dir, output_dir, started,
                           notes="pipeline start")
    write_json(output_dir / "result.json", skel)

    # 输入缺失/不可读归入 degradations（空目录不视为程序错误）；
    # 内容损坏（bad_json 等）才计入 errors。
    errors = [e for e in case_errs if e != "missing"]
    degradations = []
    if case_data is None:
        degradations.append("case.json missing or unreadable")
    if task_mat.error:
        degradations.append("task.md: %s" % task_mat.error)
    for m in materials:
        if m.error:
            degradations.append("material %s: %s" % (m.path, m.error))
    has_input = (case_data is not None) or task_mat.ok() or any(m.ok() for m in materials)

    # 模式识别
    pattern, top_kw, score = detect_pattern(case_data, task_mat, materials)

    # 归一化条目
    normalized, norm_degradations = normalize_items(pattern, case_data, materials)
    degradations.extend(norm_degradations)

    # 生成插件包
    title = None
    if isinstance(case_data, dict):
        title = _first_of(case_data, ("title", "课题", "场景", "scenario"))
    if not title and task_mat.ok():
        first = task_mat.text.splitlines()[0] if task_mat.text.splitlines() else ""
        title = first.lstrip("#").strip() or None
    title = title or PATTERN_LABEL[pattern]

    default_rules = {
        "screening_merge": ["双方决策类别不同即列为待讨论",
                            "最终决定由双方讨论后写入 final 字段，未讨论标 pending_human"],
        "figure_review": ["每幅小图关联原图并标出裁剪区域，缺裁剪信息不得臆造坐标",
                          "审稿者批注直接记录在图件条目上，制图者据此定位"],
        "handoff": ["关键结论指回原材料的逐字片段",
                    "冲突信息同时记录并标 source_conflict"],
    }
    spec = {
        "pattern": pattern,
        "name": plugin_name(title, pattern),
        "title": title,
        "description": "科研协作环节：%s。可复用的 DSH 插件，让双方接力、核对并落到可追溯的共同产物。" % PATTERN_LABEL[pattern],
        "roles": ["成员A", "成员B"],
        "handoff_unit": "文献编号" if pattern == "screening_merge" else ("图件" if pattern == "figure_review" else "材料"),
        "rules": default_rules.get(pattern, []),
    }
    out_paths = build_plugin(output_dir, spec)
    write_json(output_dir / "plugin" / "input_normalized.json", {
        "case_id": case_id, "pattern": pattern, "title": title,
        "roles": spec["roles"], "handoff_unit": spec["handoff_unit"],
        "items": normalized,
    })

    # 跑生成的插件
    plugin_summary, plugin_errs = run_plugin_process(output_dir, work_dir)
    errors.extend(plugin_errs)

    # 证据映射
    corpus = collect_corpus(case_data, task_mat, materials)
    sources = build_evidence(case_id, pattern, top_kw, corpus, normalized, degradations)
    evidence_path = output_dir / "evidence_map.json"
    write_json(evidence_path, {
        "case_id": case_id, "pattern": pattern, "pattern_evidence": top_kw,
        "sources": sources, "item_count": len(normalized),
    })

    # 收敛 result.json（基于骨架原地升级，保留完整 change_log 历史）
    if not has_input:
        status = "input_error" if errors else "insufficient_evidence"
    elif not normalized:
        status = "insufficient_evidence" if not errors else "partial"
    else:
        status = "ok" if not errors else "partial"
    outputs = {
        "plugin_dir": "plugin/",
        "plugin_skill": "plugin/SKILL.md",
        "readme": "plugin/README.md",
        "artifact": "artifact.md",
        "evidence_map": "evidence_map.json",
        "plugin_result": "plugin_result.json",
        "plugin_summary": plugin_summary,
    }
    skel["status"] = status
    skel["outputs"] = outputs
    skel["sources"] = sources
    if normalized:
        skel["uncertainty"] = []
    elif not has_input:
        skel["uncertainty"] = [
            "输入目录无可用材料（case.json/task.md/materials 均缺失或不可读），"
            "status=insufficient_evidence，未生成协作产物"]
    else:
        skel["uncertainty"] = [
            "未从材料中解析出可合并/核对的条目，status=insufficient_evidence；"
            "请人工补充 plugin/input_normalized.json 后运行 --finalize"]
    skel["errors"] = errors
    skel["degradations"] = degradations
    skel["change_log"].append({"at": now_iso(), "action": "finalized",
                               "pattern": pattern, "status": status})
    skel["runtime"]["finished_at"] = now_iso()
    skel["runtime"]["pattern"] = pattern
    # 契约键回填实际产物路径与可核对的计数/列表
    contract_extra = {}
    if pattern == "screening_merge":
        disc_keys = []
        for it in normalized:
            kinds = {d.get("decision") for d in (it.get("decisions") or []) if d.get("decision")}
            if len(kinds) > 1:
                disc_keys.append(it.get("key"))
        contract_extra["disagreements"] = disc_keys
        contract_extra["分歧"] = disc_keys
    filled = fill_contract_values(contract_echo, outputs, contract_extra)
    for k, v in filled.items():
        if k not in RESERVED_KEYS:
            skel[k] = v
    write_json(output_dir / "result.json", skel)
    return 0


def run_finalize(args):
    """不重建骨架与插件，重跑插件 process.py 并重建证据与收敛。"""
    output_dir = Path(args.output)
    normalized_path = output_dir / "plugin" / "input_normalized.json"
    if not normalized_path.exists():
        # 没有归一化数据：写最小合法结果
        write_json(output_dir / "result.json", {
            "case_id": None, "status": "insufficient_evidence",
            "outputs": {}, "sources": [], "uncertainty": [
                "plugin/input_normalized.json 缺失，无法重跑"], "change_log": [
                {"at": now_iso(), "action": "finalize_aborted"}],
            "errors": [], "degradations": []})
        return 0
    # 重读原始输入以重建证据
    input_dir = Path(args.input)
    case_data, _, task_mat, materials = read_all_inputs(input_dir)
    case_id = find_case_id(case_data) if case_data is not None else None
    normalized = json.loads(normalized_path.read_text(encoding="utf-8-sig"))
    items = normalized.get("items") or []
    pattern = normalized.get("pattern") or "handoff"
    corpus = collect_corpus(case_data, task_mat, materials)
    sources = build_evidence(case_id, pattern, "", corpus, items, [])
    write_json(output_dir / "evidence_map.json",
               {"case_id": case_id, "pattern": pattern, "sources": sources,
                "item_count": len(items)})
    plugin_summary, errs = run_plugin_process(output_dir, Path(args.work))
    try:
        prev = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        prev = {}
    prev.update({
        "case_id": case_id, "status": "ok" if (not errs and items) else "partial",
        "outputs": {**(prev.get("outputs") or {}),
                    "artifact": "artifact.md", "evidence_map": "evidence_map.json",
                    "plugin_result": "plugin_result.json", "plugin_summary": plugin_summary},
        "sources": sources, "errors": errs,
    })
    prev.setdefault("change_log", []).append({"at": now_iso(), "action": "finalize"})
    prev.setdefault("uncertainty", [])
    prev.setdefault("degradations", [])
    write_json(output_dir / "result.json", prev)
    return 0


def main(argv):
    args = parse_args(argv)
    started = now_iso()
    if args.skeleton_only:
        input_dir, output_dir = Path(args.input), Path(args.output)
        output_dir.mkdir(parents=True, exist_ok=True)
        case_data, _, _, _ = read_all_inputs(input_dir)
        case_id = find_case_id(case_data) if case_data is not None else None
        contract = find_output_contract(case_data) if case_data is not None else None
        skel = skeleton_result(case_id, echo_contract(contract), input_dir, output_dir,
                               started, notes="skeleton_only")
        write_json(output_dir / "result.json", skel)
        return 0
    if args.finalize:
        return run_finalize(args)
    return run_full(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
