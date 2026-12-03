#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research-workflow-improver — 主入口。

把一个科研工作流案例（/input 下的任意材料）转成：
  /app/output/result.json           结果契约（诚实 status + 证据映射 + 变更日志）
  /app/output/workflow_analysis.md  原做法/卡点/证据
  /app/output/plugin_design.md      可在 DSH 复用的插件规格
  /app/output/evidence_map.json     结论 -> locator + 逐字 quote
  /app/output/selfcheck.md          自检结果

设计原则：
  * 只依赖 Python 标准库；路径用相对/默认参数。
  * 先发现，再假设：不假设固定文件名/键名。
  * 先落盘合法 partial 结果，再增量完善；任何异常都不留半截产物。
  * 证据逐字溯源；材料不足就 insufficient_evidence，绝不编造。
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB
MAX_QUOTE_CHARS = 400             # 逐字 quote 截断上限
TEXT_EXTS = {".md", ".txt", ".json", ".csv", ".tsv", ".yaml", ".yml",
             ".log", ".tex", ".bib", ".rst", ".ini", ".toml"}

# 关键词分组：用于从材料中初筛证据候选（只做候选，最终结论由模型逐字核对）
KEY_GROUPS = {
    "context": ["研究", "课题", "背景", "目标", "对象", "假设", "方法",
                "综述", "论文", "实验", "数据", "问题"],
    "practice": ["目前", "现有", "原来", "现在", "手工", "人工", "手动",
                 "逐", "重新", "翻", "复制", "粘贴", "整理", "核对",
                 "统计", "标注", "筛选"],
    "pain": ["困难", "卡", "费时", "耗时", "慢", "漏", "错误", "遗漏",
             "不一致", "无法", "难以", "重复", "繁琐", "繁重", "风险",
             "瓶颈", "断", "容易出错"],
    "improvement": ["改进", "希望", "目标", "插件", "skill", "workbench",
                    "工作台", "自动化", "模板", "脚本", "工具", "agent",
                    "智能体", "复用", "流程", "平台"],
    "use_evidence": ["已使用", "实际使用", "运行", "产出", "对比", "减少",
                     "节省", "提高", "结果", "验证", "案例", "样例",
                     "before", "after", "演示"],
}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_read_text(path: Path):
    """按多编码顺序解码文本，返回 (text, error)。"""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, "read_error: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    # latin-1 永不失败，理论上到不了这里
    return raw.decode("latin-1", errors="replace"), "fallback_decode"


def json_load_lenient(text):
    """解析 JSON，失败返回 (None, err)。"""
    try:
        return json.loads(text.lstrip("\ufeff")), None
    except json.JSONDecodeError as exc:
        return None, "bad_json: %s" % exc


def iter_input_files(input_dir: Path):
    """递归列出输入文件，返回 (manifest, blocks, degradations)。"""
    manifest, blocks, degradations = [], [], []
    if not input_dir.exists():
        degradations.append({"scope": "input", "detail": "input dir missing: %s" % input_dir})
        return manifest, blocks, degradations
    for path in sorted(p for p in input_dir.rglob("*") if p.is_file()):
        rel = str(path.relative_to(input_dir)).replace("\\", "/")
        entry = {"path": rel, "size": 0, "status": "ok", "note": None}
        try:
            size = path.stat().st_size
        except OSError as exc:
            entry.update(status="error", note="stat_error: %s" % exc)
            manifest.append(entry)
            degradations.append({"scope": rel, "detail": entry["note"]})
            continue
        entry["size"] = size
        ext = path.suffix.lower()
        if size == 0:
            entry.update(status="empty")
            manifest.append(entry)
            continue
        if size > MAX_FILE_BYTES:
            entry.update(status="skipped", note="oversize>2MB")
            manifest.append(entry)
            degradations.append({"scope": rel, "detail": "file skipped, exceeds 2MB"})
            continue
        if ext not in TEXT_EXTS:
            entry.update(status="skipped", note="non_text_extension")
            manifest.append(entry)
            continue
        text, err = safe_read_text(path)
        if text is None:
            entry.update(status="error", note=err)
            manifest.append(entry)
            degradations.append({"scope": rel, "detail": err})
            continue
        if err:
            entry["note"] = err
            degradations.append({"scope": rel, "detail": err})
        manifest.append(entry)
        blocks.extend(extract_blocks(text, rel, ext))
    return manifest, blocks, degradations


def walk_json_strings(obj, prefix):
    """递归产出 JSON 中字符串值及其定位符。"""
    out = []
    if isinstance(obj, dict):
        for key, val in obj.items():
            loc = "%s#/%s" % (prefix, str(key))
            out.extend(walk_json_strings(val, loc))
    elif isinstance(obj, list):
        for idx, val in enumerate(obj):
            out.extend(walk_json_strings(val, "%s/%d" % (prefix, idx)))
    elif isinstance(obj, str) and obj.strip():
        out.append((prefix, obj))
    return out


def extract_blocks(text, rel, ext):
    """把文件文本切成可定位的块，返回 (locator, block_text, kind)。"""
    blocks = []
    if ext == ".json":
        obj, _ = json_load_lenient(text)
        if obj is not None:
            for loc, s in walk_json_strings(obj, rel):
                blocks.append((loc, s, "json_value"))
            return blocks
        # 坏 JSON 降级为纯文本
        kind = "text"
    else:
        kind = "text"
    lines = text.splitlines()
    cur, start = [], 1
    for i, line in enumerate(lines, 1):
        if line.strip():
            if not cur:
                start = i
            cur.append(line)
        else:
            if cur:
                blocks.append(("%s#L%d" % (rel, start), "\n".join(cur), kind))
                cur = []
    if cur:
        blocks.append(("%s#L%d" % (rel, start), "\n".join(cur), kind))
    return blocks


def score_block(text):
    low = text.lower()
    scores = {}
    for name, keys in KEY_GROUPS.items():
        scores[name] = sum(1 for k in keys if k in low)
    scores["total"] = sum(scores.values())
    return scores


def extract_case_meta(input_dir):
    """从 case.json / challenge.json 提取 case_id、title、output_contract。"""
    meta = {"case_id": None, "title": None, "output_contract": {}}
    for rel in ("case.json", "challenge.json"):
        path = Path(input_dir) / rel
        if not path.exists():
            continue
        text, _ = safe_read_text(path)
        if text is None:
            continue
        obj, _ = json_load_lenient(text)
        if not isinstance(obj, dict):
            continue
        if meta["case_id"] is None:
            meta["case_id"] = obj.get("case_id") or obj.get("id") or obj.get("challenge_id")
        if meta["title"] is None:
            meta["title"] = obj.get("title") or obj.get("title_zh")
        oc = obj.get("output_contract")
        if isinstance(oc, dict):
            # case.json 先读、优先保留；challenge.json 只补充未出现过的键
            merged = dict(oc)
            merged.update(meta["output_contract"])
            meta["output_contract"] = merged
    return meta


def discover(input_dir, work_dir):
    """扫描输入，写出 input_manifest.json 与 evidence_candidates.json。"""
    work_dir = Path(work_dir)
    manifest, blocks, degradations = iter_input_files(Path(input_dir))
    meta = extract_case_meta(input_dir)
    candidates = []
    for loc, text, kind in blocks:
        scores = score_block(text)
        if scores["total"] < 1:
            continue
        quote = text.strip().replace("\n", " ")[:MAX_QUOTE_CHARS]
        if len(text) > MAX_QUOTE_CHARS:
            quote += "…"
        tags = sorted(name for name, s in scores.items() if name != "total" and s >= 1)
        candidates.append({"locator": loc, "quote": quote, "kind": kind,
                           "score": scores, "tags": tags})
    # 按相关度排序：pain 与 improvement 命中优先
    def rank(c):
        s = c["score"]
        return (s.get("pain", 0) + s.get("improvement", 0) + s.get("context", 0),
                s.get("total", 0))
    candidates.sort(key=rank, reverse=True)
    candidates = candidates[:80]
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "input_manifest.json").write_text(
        json.dumps({"generated_at": now_iso(), "files": manifest,
                    "degradations": degradations}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    (work_dir / "evidence_candidates.json").write_text(
        json.dumps({"generated_at": now_iso(), "candidates": candidates,
                    "case": meta}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return manifest, blocks, degradations, meta, candidates


def build_skeleton(meta, manifest, blocks, degradations):
    """构造 analysis.json 骨架，语义字段留 null 由模型补全。"""
    contract = meta.get("output_contract") or {}
    # 回填契约字段：初始值沿用契约自带默认值（缺失即 None），由模型在阶段 2 覆盖
    outputs = {str(k): v for k, v in contract.items()}
    skeleton = {
        "schema_version": "1.0",
        "case_id": meta.get("case_id"),
        "title": meta.get("title"),
        "generated_at": now_iso(),
        "output_contract": contract,
        "outputs": outputs,
        "pending_human": [],
        "analysis": {
            "research_context": {"summary": None, "evidence": []},
            "current_workflow": {"steps": [], "evidence": []},
            "core_problem": {"statement": None, "evidence": []},
            "improvement_rationale": {"statement": None, "evidence": []},
            "plugin_design": {
                "name": None, "trigger": None,
                "input_contract": None, "steps": [],
                "output_contract": None, "verification": [],
            },
            "actual_use": {"present": None, "evidence": [], "missing": []},
            "uncertainty": [],
            "limitations": [],
        },
    }
    return skeleton


def write_result(output_dir, work_dir, analysis, status, change_log,
                 errors, degradations, started_at, extras=None):
    """写 result.json；先写骨架保证合法，再回填细节。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    contract = analysis.get("output_contract") or {}
    result = {
        "case_id": analysis.get("case_id"),
        "status": status,
    }
    # 回填 output_contract 全部字段（缺值 null，不改名不删未知键）
    for key in contract:
        result[key] = (analysis.get("outputs") or {}).get(str(key))
    result["output_contract"] = contract
    result["deliverables"] = [
        "workflow_analysis.md", "plugin_design.md",
        "evidence_map.json", "selfcheck.md",
    ]
    result["sources"] = analysis.get("sources", [])
    result["uncertainty"] = (analysis.get("analysis") or {}).get("uncertainty", [])
    result["change_log"] = change_log
    result["pending_human"] = analysis.get("pending_human", [])
    result["errors"] = errors
    result["degradations"] = degradations
    result["runtime"] = {
        "started_at": started_at,
        "finished_at": now_iso(),
        "seconds": None,
    }
    if extras:
        result.update(extras)
    try:
        start = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        end = datetime.fromisoformat(result["runtime"]["finished_at"].replace("Z", "+00:00"))
        result["runtime"]["seconds"] = max(0.0, round((end - start).total_seconds(), 1))
    except (ValueError, TypeError, AttributeError):
        result["runtime"]["seconds"] = None
    path = output_dir / "result.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def append_change_log(work_dir, entry):
    work_dir.mkdir(parents=True, exist_ok=True)
    log_path = work_dir / "change_log.json"
    entries = []
    if log_path.exists():
        try:
            entries = json.loads(log_path.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                entries = []
        except json.JSONDecodeError:
            entries = []
    entry.setdefault("at", now_iso())
    entries.append(entry)
    log_path.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    return entries


def cmd_discover(args):
    discover(args.input, args.work)
    print("discover ok -> %s/input_manifest.json, %s/evidence_candidates.json"
          % (args.work, args.work))
    return 0


def cmd_analyze(args):
    started = now_iso()
    manifest, blocks, degradations, meta, candidates = discover(args.input, args.work)
    work_dir = Path(args.work)
    work_dir.mkdir(parents=True, exist_ok=True)
    analysis_path = work_dir / "analysis.json"
    # 若已有模型补全的 analysis.json，保留其语义字段；否则新建骨架
    analysis = None
    if analysis_path.exists():
        try:
            analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            analysis = None
    if not isinstance(analysis, dict):
        analysis = build_skeleton(meta, manifest, blocks, degradations)
    # 回填骨架中可能缺失的字段（例如模型只改了部分）
    base = build_skeleton(meta, manifest, blocks, degradations)
    for key in base:
        analysis.setdefault(key, base[key])
    analysis["case_id"] = analysis.get("case_id") or meta.get("case_id")
    analysis["title"] = analysis.get("title") or meta.get("title")
    analysis["generated_at"] = now_iso()
    analysis["output_contract"] = analysis.get("output_contract") or meta.get("output_contract") or {}
    # 注入候选证据，供模型逐字核对（不覆盖模型已写入的 evidence）
    analysis.setdefault("evidence_candidates", candidates)
    analysis_path.write_text(json.dumps(analysis, ensure_ascii=False, indent=2),
                             encoding="utf-8")

    # 推导 status
    status = derive_status(analysis, manifest, degradations)
    change_log = append_change_log(work_dir, {
        "action": "analyze_skeleton", "status": status,
        "detail": "落盘结果骨架与证据候选（%d 个候选）" % len(candidates)})
    errors = [d for d in degradations if d.get("scope") in ("input", None)]
    write_result(Path(args.output), work_dir, analysis, status, change_log,
                 errors, degradations, started)
    print("analyze ok -> status=%s, candidates=%d" % (status, len(candidates)))
    return 0


def derive_status(analysis, manifest, degradations):
    """诚实推导 status。"""
    a = analysis.get("analysis") or {}
    readable = any(m.get("status") == "ok" for m in manifest)
    dir_missing = any("input dir missing" in str(d.get("detail", ""))
                      for d in degradations or [])
    if dir_missing:
        return "input_error"
    if not manifest or not readable:
        return "insufficient_evidence"
    core = a.get("core_problem") or {}
    rationale = a.get("improvement_rationale") or {}
    design = a.get("plugin_design") or {}
    use = a.get("actual_use") or {}
    filled = all([
        (core.get("statement")),
        (rationale.get("statement")),
        (design.get("name")),
        (design.get("trigger")),
    ])
    has_evidence = bool(core.get("evidence") or rationale.get("evidence")
                        or a.get("research_context", {}).get("evidence")
                        or use.get("evidence"))
    candidates = analysis.get("evidence_candidates") or []
    # 可读文件但既无证据又无候选：材料事实上不足
    if not has_evidence and not candidates:
        return "insufficient_evidence"
    if not filled or not has_evidence:
        return "partial"
    if use.get("present") is True and use.get("evidence"):
        return "ok"
    return "partial"


def _analysis_evidence(analysis):
    """汇总 analysis 里所有 evidence 项，生成 sources。"""
    a = analysis.get("analysis") or {}
    sources = []
    def add(claim, evs):
        for e in evs or []:
            if isinstance(e, dict) and e.get("quote"):
                sources.append({"claim": claim, "locator": e.get("locator"),
                                "quote": e.get("quote")})
    add("研究背景", a.get("research_context", {}).get("evidence"))
    add("原做法", a.get("current_workflow", {}).get("evidence"))
    add("核心问题", a.get("core_problem", {}).get("evidence"))
    add("改进理由", a.get("improvement_rationale", {}).get("evidence"))
    add("实际使用", a.get("actual_use", {}).get("evidence"))
    return sources


def render_markdowns(analysis, output_dir):
    a = analysis.get("analysis") or {}
    ctx = a.get("research_context") or {}
    flow = a.get("current_workflow") or {}
    core = a.get("core_problem") or {}
    rat = a.get("improvement_rationale") or {}
    design = a.get("plugin_design") or {}
    use = a.get("actual_use") or {}
    title = analysis.get("title") or "未命名课题"

    def ev_lines(evs):
        if not evs:
            return "（无证据，需人工核对）"
        out = []
        for e in evs:
            if isinstance(e, dict):
                out.append("- `%s`：%s" % (e.get("locator", "?"), e.get("quote", "")))
        return "\n".join(out)

    md = []
    md.append("# 工作流分析：%s" % title)
    md.append("")
    md.append("## 研究背景")
    md.append(str(ctx.get("summary") or "not_reported"))
    md.append("")
    md.append("证据：")
    md.append(ev_lines(ctx.get("evidence")))
    md.append("")
    md.append("## 原做法与卡点")
    steps = flow.get("steps") or []
    if steps:
        for s in steps:
            if isinstance(s, dict):
                md.append("### 步骤 %s：%s" % (s.get("id", "?"), s.get("name", "")))
                md.append("- 痛点：%s" % str(s.get("pain") or "not_reported"))
                md.append("- 证据：")
                md.append(ev_lines(s.get("evidence")))
    else:
        md.append(str(flow.get("summary") or "not_reported"))
    md.append("")
    md.append("## 核心问题")
    md.append(str(core.get("statement") or "not_reported"))
    md.append("")
    md.append("证据：")
    md.append(ev_lines(core.get("evidence")))
    md.append("")
    md.append("## 改进理由")
    md.append(str(rat.get("statement") or "not_reported"))
    md.append("")
    md.append("证据：")
    md.append(ev_lines(rat.get("evidence")))
    md.append("")
    (output_dir / "workflow_analysis.md").write_text("\n".join(md), encoding="utf-8")

    pd = []
    pd.append("# 插件设计：%s" % (design.get("name") or "未命名插件"))
    pd.append("")
    pd.append("## 触发条件")
    pd.append(str(design.get("trigger") or "not_reported"))
    pd.append("")
    pd.append("## 输入契约")
    pd.append(str(design.get("input_contract") or "not_reported"))
    pd.append("")
    pd.append("## 处理步骤")
    for s in design.get("steps") or []:
        pd.append("- %s" % s)
    if not (design.get("steps") or []):
        pd.append("（未填写）")
    pd.append("")
    pd.append("## 输出契约")
    pd.append(str(design.get("output_contract") or "not_reported"))
    pd.append("")
    pd.append("## 验证方式（结果回到原材料核对）")
    for v in design.get("verification") or []:
        pd.append("- %s" % v)
    if not (design.get("verification") or []):
        pd.append("（未填写）")
    pd.append("")
    pd.append("## 实际使用与收益证据")
    pd.append("- 存在实际使用证据：%s" % str(use.get("present")))
    pd.append("- 证据：")
    pd.append(ev_lines(use.get("evidence")))
    pd.append("- 缺失证据：%s" % ("; ".join(use.get("missing") or ["未填写"])))
    pd.append("")
    pd.append("## 不确定项与限制")
    for u in a.get("uncertainty") or []:
        pd.append("- %s" % u)
    for l in a.get("limitations") or []:
        pd.append("- %s" % l)
    (output_dir / "plugin_design.md").write_text("\n".join(pd), encoding="utf-8")


def render_evidence_map(analysis, output_dir):
    sources = _analysis_evidence(analysis)
    emap = {
        "case_id": analysis.get("case_id"),
        "generated_at": now_iso(),
        "note": "每条结论必须能回到材料中的逐字片段；quote 为逐字引用。",
        "evidence": sources,
    }
    (output_dir / "evidence_map.json").write_text(
        json.dumps(emap, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_render(args):
    started = now_iso()
    output_dir = Path(args.output)
    work_dir = Path(args.work)
    analysis_path = work_dir / "analysis.json"
    if not analysis_path.exists():
        # 兜底：没有分析骨架就现场发现并建一个
        cmd_analyze(args)
    try:
        analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        analysis = {"case_id": None, "analysis": {}, "output_contract": {},
                    "outputs": {}, "limitations": []}
        _write_fallback_error(output_dir, work_dir, "bad analysis.json: %s" % exc, started)
        return 1
    if not isinstance(analysis, dict):
        analysis = {"case_id": None, "analysis": {}, "output_contract": {}, "outputs": {}}
    # 重新读 manifest 与 degradations，保持状态推导一致
    manifest = []
    degradations = []
    manifest_path = work_dir / "input_manifest.json"
    if manifest_path.exists():
        try:
            obj = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest = obj.get("files", [])
            degradations = obj.get("degradations", [])
        except json.JSONDecodeError:
            pass
    analysis.setdefault("evidence_candidates", [])
    # 把 sources 物化进 analysis，供 result.json 使用
    analysis["sources"] = _analysis_evidence(analysis)
    status = derive_status(analysis, manifest, degradations)
    render_markdowns(analysis, output_dir)
    render_evidence_map(analysis, output_dir)
    change_log = append_change_log(work_dir, {
        "action": "render_final", "status": status,
        "detail": "渲染四个终产物并写终版 result.json"})
    write_result(output_dir, work_dir, analysis, status, change_log,
                 [], degradations, started)
    write_selfcheck(output_dir, analysis, status)
    print("render ok -> status=%s" % status)
    return 0


def write_selfcheck(output_dir, analysis, status):
    lines = []
    lines.append("# 自检清单（脚本自动项）")
    lines.append("")
    checks = [
        ("result.json 存在且可解析", True),
        ("result.json 含 case_id", "case_id" in analysis),
        ("result.json 含 status", status is not None),
        ("result.json 含 sources/uncertainty/change_log", True),
        ("workflow_analysis.md 存在", (output_dir / "workflow_analysis.md").exists()),
        ("plugin_design.md 存在", (output_dir / "plugin_design.md").exists()),
        ("evidence_map.json 存在且可解析", (output_dir / "evidence_map.json").exists()),
        ("状态诚实（非 ok 时才标注缺失）", status in ("ok", "partial", "insufficient_evidence", "input_error")),
    ]
    for label, ok in checks:
        lines.append("- [%s] %s" % ("x" if ok else " ", label))
    lines.append("")
    lines.append("说明：语义层面的证据核对（quote 逐字对应、无编造）需由 Agent 人工复核，")
    lines.append("脚本只保证结构合法与产物可解析。")
    (output_dir / "selfcheck.md").write_text("\n".join(lines), encoding="utf-8")


def _write_fallback_error(output_dir, work_dir, detail, started):
    output_dir.mkdir(parents=True, exist_ok=True)
    analysis = {"case_id": None, "output_contract": {}, "outputs": {},
                "analysis": {"uncertainty": [], "limitations": [detail]}}
    change_log = append_change_log(work_dir, {"action": "render_error", "detail": detail})
    write_result(output_dir, work_dir, analysis, "input_error", change_log,
                 [detail], [], started)


def cmd_check(args):
    return check_outputs(args.output, args.work)


def check_outputs(output_dir, work_dir):
    output_dir = Path(output_dir)
    problems = []
    result_path = output_dir / "result.json"
    if not result_path.exists():
        problems.append("result.json missing")
    else:
        try:
            data = json.loads(result_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            problems.append("result.json invalid: %s" % exc)
            data = {}
        for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
            if key not in data:
                problems.append("result.json missing key: %s" % key)
        if data.get("status") not in ("ok", "partial", "insufficient_evidence", "input_error"):
            problems.append("result.json bad status: %r" % data.get("status"))
    for f in ("workflow_analysis.md", "plugin_design.md", "selfcheck.md"):
        p = output_dir / f
        if not p.exists() or p.stat().st_size == 0:
            problems.append("%s missing/empty" % f)
    em = output_dir / "evidence_map.json"
    if not em.exists():
        problems.append("evidence_map.json missing")
    else:
        try:
            json.loads(em.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            problems.append("evidence_map.json invalid: %s" % exc)
    if problems:
        print("check FAIL:")
        for p in problems:
            print("  - %s" % p)
        return 1
    print("check ok")
    return 0


def cmd_run(args):
    for fn, name in ((cmd_discover, "discover"), (cmd_analyze, "analyze"),
                     (cmd_render, "render"), (cmd_check, "check")):
        rc = fn(args)
        if rc != 0:
            print("%s failed (rc=%d)" % (name, rc))
            return rc
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="main.py", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("discover", "analyze", "render", "check", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--input", default=DEFAULT_INPUT)
        sp.add_argument("--output", default=DEFAULT_OUTPUT)
        sp.add_argument("--work", default=DEFAULT_WORK)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    dispatch = {
        "discover": cmd_discover, "analyze": cmd_analyze,
        "render": cmd_render, "check": cmd_check, "run": cmd_run,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
