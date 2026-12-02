#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统计分析与结果解读 Skill 入口（main）。

命令（在 Skill 安装目录执行，如 /skills/weekly-skill）：
  python scripts/main.py init      建索引 + 立即落盘 partial result.json 骨架（前 3 分钟必做）
  python scripts/main.py survey    打印材料 / 工具清单
  python scripts/main.py inspect   打印数据字典、每表 schema 与列类型
  python scripts/main.py analyze   确定性清洗 + 描述统计 + 假设检验 + 效应量 + CI（写 /app/work）
  python scripts/main.py check     校验 result.json 与契约字段
  python scripts/main.py build     汇总 result.json + 主产物到 /app/output
  python scripts/main.py selfcheck 只复检 /app/output 产物

设计：把"读材料 → 建数据字典 → 清洗 → 描述统计 → 假设检验（先正态性/方差齐性）
→ 效应量/CI → 结果解释"固化为确定性步骤。所有数字从实际数据算得，本脚本不编造。
输出契约以 /input/case.json 的 output_contract 为准逐键回填；缺值写 null/[]，
再加信封字段 status / sources / uncertainty / change_log / errors / degradations /
pending_human / runtime。任何异常都退出码 0 并留下合法 result.json。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import analysis as A  # noqa: E402
import statlib as S   # noqa: E402

VERSION = "1.0.0"
TASK_LABEL = "统计分析与结果解读（analysis-02）"
STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
LIST_FIELDS = {"sources", "uncertainty", "change_log", "changes", "errors", "degradations",
               "pending_human", "claims", "uncertainties", "exceptions", "findings",
               "warnings", "limitations"}
DICT_FIELDS = {"result", "analysis", "statistics", "stats", "runtime", "summary",
               "descriptive", "inferential", "quality", "effects", "interpretation",
               "data_quality", "cleaning", "coverage", "meta", "metadata"}

_STATE = {"errors": [], "degradations": [], "changes": [], "steps": [], "started": time.time()}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def step(name: str) -> None:
    _STATE["steps"].append(name)


def degrade(item: str) -> None:
    _STATE["degradations"].append(item)


def fail_hard(item: str) -> None:
    _STATE["errors"].append(item)


def record_change(action: str, before, after, reason: str) -> None:
    _STATE["changes"].append({"id": f"C{len(_STATE['changes']) + 1}", "time": now_iso(),
                              "action": action, "before": before, "after": after,
                              "reason": reason})


def save_state(work: Path) -> None:
    write_json(work / "state.json", {"errors": list(_STATE["errors"]),
                                     "degradations": list(_STATE["degradations"]),
                                     "changes": list(_STATE["changes"]),
                                     "saved_at": now_iso()})


def load_state(work: Path) -> None:
    obj, _ = A.load_json(work / "state.json")
    if isinstance(obj, dict):
        for item in obj.get("errors", []):
            if item not in _STATE["errors"]:
                _STATE["errors"].append(item)
        for item in obj.get("degradations", []):
            if item not in _STATE["degradations"]:
                _STATE["degradations"].append(item)
        for item in obj.get("changes", []):
            if item not in _STATE["changes"]:
                _STATE["changes"].append(item)


def ensure_dir(path: Path):
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True, ""
    except OSError as exc:
        return False, f"{exc.__class__.__name__}: {exc}"


def write_json(path: Path, obj) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return True
    except OSError as exc:
        fail_hard(f"write failed {path}: {exc.__class__.__name__}")
        return False


def write_text(path: Path, text: str) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(str(text).encode("utf-8"))
        return True
    except OSError as exc:
        fail_hard(f"write failed {path}: {exc.__class__.__name__}")
        return False


def resolve_dirs(args):
    input_root = Path(getattr(args, "input", None) or "/input").expanduser()
    work = Path(getattr(args, "work", None) or "/app/work").expanduser()
    output = Path(getattr(args, "output", None) or "/app/output").expanduser()
    ok, err = ensure_dir(work)
    if not ok:
        fallback = Path.cwd() / "skill_work"
        if ensure_dir(fallback)[0]:
            degrade(f"work dir {work} unusable ({err}), fallback {fallback}")
            work = fallback
    ok, err = ensure_dir(output)
    if not ok:
        fallback = Path.cwd() / "skill_output"
        if ensure_dir(fallback)[0]:
            degrade(f"output dir {output} unusable ({err}), fallback {fallback}")
            output = fallback
    return input_root, work, output


def load_case(input_root: Path):
    obj, err = A.load_json(input_root / "case.json")
    if err:
        fail_hard(f"case.json unavailable: {err}")
    return obj if isinstance(obj, dict) else {}


def read_task(input_root: Path) -> str:
    p = input_root / "task.md"
    if p.is_file():
        try:
            return A.read_bytes(p)
        except OSError as exc:
            fail_hard(f"task.md read failed: {exc}")
            return ""
    return ""


def contract_keys(case: dict) -> list:
    """从 case.json 的 output_contract 提取业务字段名（dict 键 / list 项 / name 字段）。"""
    raw = case.get("output_contract")
    keys = []
    if isinstance(raw, dict):
        keys = [str(k) for k in raw.keys()]
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                for cand in ("name", "key", "field", "field_id"):
                    if isinstance(item.get(cand), str) and item[cand].strip():
                        keys.append(item[cand].strip())
                        break
    if not keys:
        degrade("output_contract missing/unparsable, fallback to default fields")
        keys = ["result", "quality", "descriptive", "inferential", "effects", "interpretation"]
    ordered, seen = [], set()
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            ordered.append(k)
    return ordered


def default_value(key: str):
    if key in LIST_FIELDS:
        return []
    if key in DICT_FIELDS:
        return {}
    return None


def classify_materials(input_root: Path) -> list:
    """清点 /input 材料，分配 source_id 与 kind（不读大文件）。"""
    materials = []
    text_exts = {".md", ".txt", ".yaml", ".yml", ".json", ".jsonl", ".rst", ".log"}
    table_exts = {".csv", ".tsv", ".tab"}
    db_exts = {".sqlite", ".sqlite3", ".db"}
    office_exts = {".xlsx", ".xls", ".docx", ".pptx"}
    pdf_exts = {".pdf"}
    idx = 0
    for p in sorted(input_root.rglob("*")):
        if not p.is_file():
            continue
        idx += 1
        ext = p.suffix.lower()
        kind = ("text" if ext in text_exts else
                "table" if ext in table_exts else
                "database" if ext in db_exts else
                "office" if ext in office_exts else
                "pdf" if ext in pdf_exts else "other")
        try:
            size = p.stat().st_size
        except OSError:
            size = -1
        materials.append({"source_id": f"S{idx}", "rel_path": str(p.relative_to(input_root)),
                          "path": str(p), "kind": kind, "size": size,
                          "skipped": size > 2_000_000})
    return materials


def probe_tools() -> dict:
    out = {}
    for mod in ("numpy", "scipy", "pandas", "matplotlib", "openpyxl", "statsmodels"):
        try:
            out[mod] = importlib.util.find_spec(mod) is not None
        except (ValueError, ModuleNotFoundError):
            out[mod] = False
    return out


def load_data_dictionary(case: dict, task_text: str) -> dict:
    """从 case.json / task.md 提取数据字典（字段语义与约束，尽力而为）。"""
    dd = {}
    for key in ("data_dictionary", "dictionary", "schema", "fields", "columns", "variables"):
        v = case.get(key)
        if isinstance(v, dict):
            dd.update(v)
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("field") or item.get("column")
                    if name:
                        dd[str(name)] = item
    # 从 task.md 中提取形如 "字段名：说明" 的行（非常保守，只作提示）
    for line in task_text.splitlines():
        line = line.strip()
        if not line or "：" not in line:
            continue
        left = line.split("：", 1)[0].strip()
        if left and len(left) <= 40 and all(ch not in left for ch in "()。，,. "):
            dd.setdefault(left, {"source": "task.md", "note": line.split("：", 1)[1].strip()[:200]})
    return dd


def cmd_init(args):
    step("init")
    input_root, work, output = resolve_dirs(args)
    case = load_case(input_root)
    keys = contract_keys(case)
    materials = classify_materials(input_root)
    index = {"case_id": case.get("case_id"), "task_instruction": case.get("task_instruction"),
             "contract_keys": keys, "materials": materials, "tools": probe_tools(),
             "generated_at": now_iso()}
    write_json(work / "index.json", index)
    write_json(work / "quality_plan.json", {
        "cleaning_rules": ["缺失：报告计数，不默认填充",
                           "异常值：IQR 1.5 规则标记，不自动删除",
                           "重复：整行完全一致去重，保留首条并记录数量",
                           "单位：以数据字典为准；单位不明写 uncertainty"],
        "test_selection": "先正态性(Shapiro-Francia 近似)/方差齐性(Brown-Forsythe)；"
                          "正态+齐→Student t/ANOVA；正态+不齐→Welch；非正态/小样本→Mann-Whitney/Kruskal-Wallis；"
                          "≥3 组不用两两 t；多重比较 Bonferroni/BH 校正"})
    # 立即落盘 partial result.json（前 3 分钟硬要求）
    payload = {"case_id": case.get("case_id") or "unknown-case", "status": "partial",
               "result": {}, "quality": {}, "descriptive": {}, "inferential": {},
               "effects": {}, "interpretation": {}}
    result, missing = fill_contract(keys, payload)
    result["case_id"] = case.get("case_id") or "unknown-case"
    result["status"] = "input_error" if not case else "partial"
    envelope = build_envelope(index, keys, missing, output)
    result.update(envelope)
    write_json(output / "result.json", result)
    write_json(work / "result.skeleton.json", result)
    print(json.dumps({"stage": "init", "case_id": result.get("case_id"),
                      "status": result.get("status"), "materials": len(materials),
                      "contract_keys": keys, "missing": missing,
                      "errors": list(_STATE["errors"]),
                      "degradations": list(_STATE["degradations"])},
                     ensure_ascii=False))
    return result


def build_envelope(index: dict, keys: list, missing: list, output: Path) -> dict:
    return {
        "sources": [{"source_id": m["source_id"], "path": m["path"], "kind": m["kind"],
                     "rel_path": m["rel_path"]} for m in index.get("materials", [])],
        "uncertainty": [],
        "change_log": list(_STATE["changes"]),
        "errors": list(_STATE["errors"]),
        "degradations": list(_STATE["degradations"]),
        "pending_human": [],
        "runtime": {"skill_version": VERSION, "task": TASK_LABEL, "steps": list(_STATE["steps"]),
                    "contract_keys": list(keys), "contract_missing": list(missing),
                    "tools": index.get("tools", {}), "result_dir": str(output),
                    "elapsed_ms": int((time.time() - _STATE["started"]) * 1000),
                    "generated_at": now_iso()},
    }


def fill_contract(keys, payload: dict):
    filled, missing = {}, []
    for key in keys:
        if key in payload:
            filled[key] = payload[key]
        else:
            filled[key] = default_value(key)
            missing.append(key)
    return filled, missing


def cmd_survey(args):
    step("survey")
    input_root, work, _ = resolve_dirs(args)
    case = load_case(input_root)
    materials = classify_materials(input_root)
    tools = probe_tools()
    print(f"case_id: {case.get('case_id')}")
    print("materials:")
    for m in materials:
        print(f"  {m['source_id']} [{m['kind']}] {m['rel_path']} ({m['size']}B"
              f"{' SKIPPED>2MB' if m['skipped'] else ''})")
    print("tools:", json.dumps(tools, ensure_ascii=False))
    print("contract_keys:", contract_keys(case))


def cmd_inspect(args):
    step("inspect")
    input_root, work, _ = resolve_dirs(args)
    case = load_case(input_root)
    dd = load_data_dictionary(case, read_task(input_root))
    tables = A.discover_tables(input_root)
    out = {"case_id": case.get("case_id"), "data_dictionary_hints": dd, "tables": []}
    for t in tables:
        if t.get("error") or t.get("skipped"):
            out["tables"].append({"path": t.get("path"), "error": t.get("error"),
                                  "skipped": t.get("skipped")})
            continue
        headers = t.get("headers", [])
        cols = [A.infer_column(t.get("rows", []), h) for h in headers]
        out["tables"].append({"path": t.get("path"), "kind": t.get("kind"),
                              "n_rows": t.get("n_rows"), "n_cols": t.get("n_cols"),
                              "columns": cols})
    write_json(work / "schema.json", out)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def _pick_group_column(table: dict) -> str:
    """选择最有可能是分组变量的列：分类列中水平数在 2..10 且不是主键。"""
    headers = table.get("headers", [])
    rows = table.get("rows", [])
    best = None
    best_score = -1
    for h in headers:
        info = A.infer_column(rows, h)
        if info["type"] != "categorical":
            continue
        lv = info.get("n_unique", 0)
        if 2 <= lv <= 10:
            score = lv  # 偏向中等水平数
            if score > best_score:
                best, best_score = h, score
    return best


def cmd_analyze(args):
    step("analyze")
    input_root, work, output = resolve_dirs(args)
    case = load_case(input_root)
    tables = A.discover_tables(input_root)
    dd = load_data_dictionary(case, read_task(input_root))
    analysis = {"case_id": case.get("case_id"), "data_dictionary_hints": dd,
                "tables": [], "figures": []}
    figures_dir = work / "figures"
    cleaned_dir = work / "cleaned"
    ensure_dir(figures_dir)
    ensure_dir(cleaned_dir)

    for ti, t in enumerate(tables, 1):
        if t.get("error") or t.get("skipped") or not t.get("headers"):
            analysis["tables"].append({"path": t.get("path"), "error": t.get("error"),
                                       "skipped": t.get("skipped")})
            continue
        headers = t["headers"]
        rows = t["rows"]
        cleaned = A.clean_table(t)
        report = cleaned["report"]
        clean_rows = cleaned["rows"]
        table_name = f"table_{ti}"
        A.write_csv(cleaned_dir / f"{table_name}.csv", headers, clean_rows)
        # 清洗/异常动作记入 change_log（持久化，供 build 汇总）
        dup = report.get("duplicates", {}).get("n_duplicates", 0)
        if dup:
            record_change("deduplicate", f"{report.get('n_raw_rows')} rows",
                          f"{report.get('n_clean_rows')} rows", "整行完全一致去重，保留首条")
        for h, m in report.get("missing", {}).items():
            if m:
                record_change("report_missing", None, f"{m} missing in {h}", "缺失计数，未填充")
        for h, o in report.get("outliers", {}).items():
            if o.get("n_outliers"):
                record_change("flag_outliers", None, f"{o['n_outliers']} in {h}",
                              "IQR 1.5 标记，未自动删除")
        desc = A.describe_table({"headers": headers, "rows": clean_rows, "path": t["path"]})
        entry = {"path": t["path"], "kind": t.get("kind"), "table": table_name,
                 "quality": report, "descriptive": desc, "comparisons": [], "correlations": []}

        # 分组比较：一个分类列 × 每个数值列（最多 6 组，避免爆炸）
        group_col = _pick_group_column(t)
        if group_col:
            num_cols = [h for h in headers if A.infer_column(rows, h)["type"] == "numeric"]
            for nc in num_cols[:6]:
                comp = A.group_comparison(clean_rows, nc, group_col)
                entry["comparisons"].append(comp)
                if comp.get("error") is None and len(comp.get("groups", [])) >= 2:
                    groups = {g: A.numeric_values(clean_rows, nc) for g in comp["groups"]}
                    groups = {g: v for g, v in groups.items() if len(v) >= 1}
                    if len(groups) >= 2:
                        svg = A.boxplot_svg(groups, title=f"{nc} by {group_col}",
                                            unit=dd.get(nc, {}).get("unit", ""))
                        fname = f"figure_{ti}_{nc.replace('/', '_').replace(' ', '_')}.svg"
                        write_text(figures_dir / fname, svg)
                        analysis["figures"].append({"path": f"figures/{fname}",
                                                    "numeric_col": nc, "group_col": group_col})

        # 数值-数值相关（仅前 2 个数值列之间，避免 O(n^2)）
        num_cols = [h for h in headers if A.infer_column(rows, h)["type"] == "numeric"]
        if len(num_cols) >= 2:
            entry["correlations"].append(A.correlation(clean_rows, num_cols[0], num_cols[1]))
        analysis["tables"].append(entry)

    write_json(work / "analysis.json", analysis)
    write_json(work / "descriptive.json", {
        "tables": [{"path": e["path"], "descriptive": e["descriptive"]}
                   for e in analysis["tables"] if "descriptive" in e]})
    for e in analysis["tables"]:
        for comp in e.get("comparisons", []):
            if comp.get("error"):
                continue
            kind = "welch_t+mann_whitney" if "welch_ttest" in comp else "anova+kruskal"
            record_change("run_test", None,
                          f"{kind} on {comp.get('numeric_col')}~{comp.get('group_col')}",
                          "按分布/设计选择检验；先做正态性与方差齐性")
    save_state(work)
    # 把分析结果合并进 result 骨架（增量改进）
    case_keys = contract_keys(case)
    result = load_current_result(output)
    result["case_id"] = case.get("case_id") or result.get("case_id") or "unknown-case"
    result["result"] = summarize_analysis(analysis)
    result["quality"] = [{"path": e["path"], "quality": e["quality"]}
                         for e in analysis["tables"] if "quality" in e]
    result["descriptive"] = [{"path": e["path"], "descriptive": e["descriptive"]}
                             for e in analysis["tables"] if "descriptive" in e]
    result["inferential"] = [{"path": e["path"], "comparisons": e["comparisons"],
                              "correlations": e["correlations"]}
                             for e in analysis["tables"]]
    result["effects"] = extract_effects(analysis)
    result["status"] = "ok" if analysis["tables"] and not _STATE["errors"] else "partial"
    if not analysis["tables"]:
        result["status"] = "insufficient_evidence"
        result.setdefault("uncertainty", []).append("未发现可分析的表格数据（csv/tsv/sqlite）")
    result["change_log"] = list(_STATE["changes"])
    result["errors"] = list(_STATE["errors"])
    result["degradations"] = list(_STATE["degradations"])
    result["runtime"] = {"skill_version": VERSION, "steps": list(_STATE["steps"]),
                         "elapsed_ms": int((time.time() - _STATE["started"]) * 1000),
                         "generated_at": now_iso()}
    write_json(output / "result.json", result)
    print(json.dumps({"stage": "analyze", "tables": len(analysis["tables"]),
                      "figures": len(analysis["figures"]), "status": result["status"]},
                     ensure_ascii=False))
    return result


def summarize_analysis(analysis: dict) -> dict:
    """把分析结果压缩成 result.summary 摘要（数字概览，供报告用）。"""
    summary = {"n_tables": len(analysis.get("tables", [])), "per_table": []}
    for e in analysis.get("tables", []):
        if "descriptive" not in e:
            summary["per_table"].append({"path": e.get("path"), "error": e.get("error")})
            continue
        s = {"path": e.get("path"), "numeric_columns": {}}
        for col, d in e["descriptive"].get("numeric_columns", {}).items():
            s["numeric_columns"][col] = {k: d[k] for k in
                                         ("n", "mean", "median", "sd", "min", "max",
                                          "q1", "q3", "iqr", "skewness", "kurtosis") if k in d}
        for comp in e.get("comparisons", []):
            if comp.get("error"):
                continue
            key = f"{comp.get('numeric_col')}~{comp.get('group_col')}"
            if "welch_ttest" in comp:
                s.setdefault("tests", {})[key] = {
                    "test": "welch_t", "p": comp["welch_ttest"].get("p"),
                    "cohens_d": comp.get("cohens_d", {}).get("d"),
                    "diff_ci": [comp.get("diff_ci", {}).get("ci_lo"),
                                comp.get("diff_ci", {}).get("ci_hi")]}
            if "anova" in comp:
                s.setdefault("tests", {})[key] = {
                    "test": "anova", "p": comp["anova"].get("p"),
                    "eta_squared": comp["anova"].get("eta_squared")}
        summary["per_table"].append(s)
    return summary


def extract_effects(analysis: dict) -> list:
    out = []
    for e in analysis.get("tables", []):
        for comp in e.get("comparisons", []):
            if "cohens_d" in comp:
                out.append({"path": e.get("path"),
                            "numeric_col": comp.get("numeric_col"),
                            "group_col": comp.get("group_col"),
                            "direction": comp.get("direction"),
                            "cohens_d": comp.get("cohens_d"),
                            "glass_delta": comp.get("glass_delta"),
                            "diff_ci": comp.get("diff_ci")})
            if "anova" in comp:
                out.append({"path": e.get("path"),
                            "numeric_col": comp.get("numeric_col"),
                            "group_col": comp.get("group_col"),
                            "eta_squared": comp["anova"].get("eta_squared"),
                            "omega_squared": comp["anova"].get("omega_squared")})
    return out


def load_current_result(output: Path) -> dict:
    obj, err = A.load_json(output / "result.json")
    return obj if isinstance(obj, dict) else {"case_id": None}


def cmd_check(args):
    step("check")
    input_root, _, output = resolve_dirs(args)
    case = load_case(input_root)
    keys = contract_keys(case)
    result = load_current_result(output)
    issues = []
    if not result.get("case_id"):
        issues.append("missing case_id")
    for k in keys:
        if k not in result:
            issues.append(f"missing contract field: {k}")
    if result.get("status") not in STATUS:
        issues.append(f"bad status: {result.get('status')!r}")
    for field in ("sources", "uncertainty", "change_log"):
        if field not in result:
            issues.append(f"missing envelope field: {field}")
    print(json.dumps({"case_id": result.get("case_id"), "status": result.get("status"),
                      "contract_keys": keys, "issues": issues}, ensure_ascii=False))
    return issues


def build_report(case: dict, analysis: dict, result: dict) -> str:
    lines = ["# 统计分析与结果解读报告", ""]
    lines.append(f"- case_id: `{case.get('case_id')}`")
    lines.append(f"- status: `{result.get('status')}`")
    lines.append(f"- generated_at: `{result.get('runtime', {}).get('generated_at')}`")
    lines.append("")
    lines.append("> 本报告由 `scripts/main.py build` 从 /app/work/analysis.json 确定性生成；"
                 "数字可复算（同输入同输出）。解释与需人工确认项请由 Agent 依据 task.md 补充，"
                 "并同步写入 result.json 的 uncertainty / pending_human / change_log。")
    lines.append("")
    for e in analysis.get("tables", []):
        if "descriptive" not in e:
            lines.append(f"## 表 {e.get('path')}")
            lines.append(f"- 读取失败或跳过：{e.get('error') or e.get('skipped')}")
            lines.append("")
            continue
        lines.append(f"## 表 {e.get('path')}")
        q = e.get("quality", {})
        lines.append(f"- 原始行数 {q.get('n_raw_rows')}；去重后 {q.get('n_clean_rows')}；"
                     f"重复 {q.get('duplicates', {}).get('n_duplicates', 0)}")
        for col, d in e["descriptive"].get("numeric_columns", {}).items():
            lines.append(f"### 数值列 `{col}`")
            lines.append(f"- n={d.get('n')}, mean={fmt(d.get('mean'))}, "
                         f"median={fmt(d.get('median'))}, sd={fmt(d.get('sd'))}, "
                         f"min={fmt(d.get('min'))}, max={fmt(d.get('max'))}, "
                         f"Q1={fmt(d.get('q1'))}, Q3={fmt(d.get('q3'))}, IQR={fmt(d.get('iqr'))}")
            if d.get("normal"):
                lines.append(f"- 正态性(Shapiro-Francia W)={fmt(d['normal'].get('W'))}"
                             f"（精确 p 需 scipy.stats.shapiro）")
            if d.get("ci_mean") and d["ci_mean"].get("ci_lo") is not None:
                lines.append(f"- 均值 95% CI: [{fmt(d['ci_mean']['ci_lo'])}, "
                             f"{fmt(d['ci_mean']['ci_hi'])}]")
            if d.get("outliers"):
                lines.append(f"- IQR 异常值：{d['outliers'].get('n_outliers')} 个（标记，未删除）")
        for comp in e.get("comparisons", []):
            if comp.get("error"):
                lines.append(f"- 分组比较 {comp.get('numeric_col')}~{comp.get('group_col')}："
                             f"{comp.get('error')}")
                continue
            lines.append(f"### 分组比较 `{comp.get('numeric_col')}` ~ `{comp.get('group_col')}`")
            if comp.get("levene") and comp["levene"].get("p") is not None:
                lines.append(f"- Brown-Forsythe 方差齐性: W={fmt(comp['levene'].get('W'))}, "
                             f"p={fmt(comp['levene'].get('p'))}")
            if "welch_ttest" in comp:
                w = comp["welch_ttest"]
                lines.append(f"- Welch t: t={fmt(w.get('t'))}, df={fmt(w.get('df'))}, "
                             f"p={fmt(w.get('p'))}")
                lines.append(f"- Mann-Whitney U: U={fmt(comp['mannwhitney'].get('U'))}, "
                             f"p={fmt(comp['mannwhitney'].get('p'))}")
                cd = comp.get("cohens_d", {})
                lines.append(f"- Cohen's d={fmt(cd.get('d'))}, Hedges' g={fmt(cd.get('g'))}, "
                             f"95% CI [{fmt(cd.get('ci_lo'))}, {fmt(cd.get('ci_hi'))}]")
                dc = comp.get("diff_ci", {})
                lines.append(f"- 均值差 {fmt(dc.get('diff'))} 95% CI "
                             f"[{fmt(dc.get('ci_lo'))}, {fmt(dc.get('ci_hi'))}]")
            if "anova" in comp:
                a = comp["anova"]
                lines.append(f"- ANOVA: F={fmt(a.get('F'))}, df=({a.get('df1')},{a.get('df2')}), "
                             f"p={fmt(a.get('p'))}, eta²={fmt(a.get('eta_squared'))}, "
                             f"omega²={fmt(a.get('omega_squared'))}")
                lines.append(f"- Kruskal-Wallis H={fmt(comp['kruskal_wallis'].get('H'))}, "
                             f"p={fmt(comp['kruskal_wallis'].get('p'))}")
        for corr in e.get("correlations", []):
            if corr.get("error"):
                continue
            p = corr.get("pearson", {})
            lines.append(f"### 相关 `{corr.get('x')}` ~ `{corr.get('y')}`")
            lines.append(f"- Pearson r={fmt(p.get('r'))}, 95% CI "
                         f"[{fmt(p.get('ci_lo'))}, {fmt(p.get('ci_hi'))}], p={fmt(p.get('p'))}")
            lines.append(f"- Spearman rho={fmt(corr.get('spearman', {}).get('rho'))}, "
                         f"p={fmt(corr.get('spearman', {}).get('p'))}")
        lines.append("")
    if not analysis.get("tables"):
        lines.append("## 无可用数据")
        lines.append("未发现可分析的表格数据；请检查 /input 材料或确认数据格式。")
    return "\n".join(lines)


def fmt(v, digits: int = 4) -> str:
    if v is None:
        return "NA"
    if isinstance(v, float):
        if v != v or v in (math.inf, -math.inf):
            return "NA"
        return f"{v:.{digits}g}"
    return str(v)


def cmd_build(args):
    step("build")
    input_root, work, output = resolve_dirs(args)
    load_state(work)  # 恢复 analyze 阶段的 errors/degradations/changes
    case = load_case(input_root)
    keys = contract_keys(case)
    analysis, err = A.load_json(work / "analysis.json")
    if analysis is None or not isinstance(analysis, dict):
        analysis = {"tables": [], "figures": []}
        degrade(f"analysis.json missing/unparsable ({err}); build runs with empty analysis")
    record_change("finalize", None, f"{len(analysis.get('tables', []))} tables",
                  "汇总 result.json 与主产物到 /app/output")

    # 用 analyze 的结果重算摘要，保证与工作稿一致
    payload = {"case_id": case.get("case_id") or "unknown-case",
               "result": summarize_analysis(analysis),
               "quality": [{"path": e["path"], "quality": e["quality"]}
                           for e in analysis.get("tables", []) if "quality" in e],
               "descriptive": [{"path": e["path"], "descriptive": e["descriptive"]}
                               for e in analysis.get("tables", []) if "descriptive" in e],
               "inferential": [{"path": e["path"], "comparisons": e.get("comparisons", []),
                                "correlations": e.get("correlations", [])}
                               for e in analysis.get("tables", [])],
               "effects": extract_effects(analysis),
               "interpretation": {"note": "由 Agent 依据 task.md 撰写；脚本不编造解释"}}
    status = "ok" if analysis.get("tables") else "insufficient_evidence"
    if _STATE["errors"]:
        status = "partial"
    if not case.get("case_id") and not case.get("output_contract"):
        status = "input_error"
    payload["status"] = status
    result, missing = fill_contract(keys, payload)
    result["case_id"] = case.get("case_id") or "unknown-case"
    result["status"] = payload["status"]

    # 信封字段
    materials = classify_materials(input_root)
    index = {"case_id": case.get("case_id"), "materials": materials, "tools": probe_tools()}
    result.update(build_envelope(index, keys, missing, output))
    if not analysis.get("tables"):
        result["uncertainty"] = ["未发现可分析的表格数据（csv/tsv/sqlite）"]
    if missing:
        result["degradations"].append(f"contract keys unfilled (defaulted): {missing}")

    # 主产物
    report_text = build_report(case, analysis, result)
    write_text(output / "analysis_report.md", report_text)
    write_json(output / "quality_checks.json",
               {"tables": [{"path": e["path"], "quality": e.get("quality")}
                           for e in analysis.get("tables", []) if "quality" in e]})
    # 复制清洗表与图
    for e in analysis.get("tables", []):
        if "table" in e:
            src = work / "cleaned" / f"{e['table']}.csv"
            if src.is_file():
                try:
                    (output / "cleaned").mkdir(parents=True, exist_ok=True)
                    (output / "cleaned" / f"{e['table']}.csv").write_bytes(src.read_bytes())
                except OSError:
                    pass
    for fig in analysis.get("figures", []):
        src = work / fig["path"]
        if src.is_file():
            try:
                (output / "figures").mkdir(parents=True, exist_ok=True)
                (output / "figures" / Path(fig["path"]).name).write_bytes(src.read_bytes())
            except OSError:
                pass
    write_text(output / "analysis_code.py", analysis_code_note())
    write_json(output / "result.json", result)
    save_state(work)
    print(json.dumps({"stage": "build", "status": result.get("status"),
                      "case_id": result.get("case_id"), "contract_missing": missing,
                      "figures": len(analysis.get("figures", []))}, ensure_ascii=False))
    return result


def analysis_code_note() -> str:
    return ('# 复算说明\n'
            '# 本 Skill 的统计计算脚本（可复跑）：\n'
            '#   python scripts/main.py init && python scripts/main.py analyze '
            '&& python scripts/main.py build\n'
            '# 数值计算代码见 scripts/statlib.py 与 scripts/analysis.py；'
            '确定性（无随机数），同输入同输出。\n'
            '# 本文件仅记录复算入口；正式分析代码在 Skill 的 scripts/ 目录。\n')


def cmd_selfcheck(args):
    step("selfcheck")
    input_root, work, output = resolve_dirs(args)
    case = load_case(input_root)
    keys = contract_keys(case)
    result = load_current_result(output)
    checks = []
    checks.append(("PASS" if result.get("case_id") else "FAIL", "case_id present"))
    missing = [k for k in keys if k not in result]
    checks.append(("PASS" if not missing else "FAIL", f"contract keys present (missing={missing})"))
    checks.append(("PASS" if result.get("status") in STATUS else "FAIL",
                   f"status valid ({result.get('status')})"))
    for f in ("sources", "uncertainty", "change_log"):
        checks.append(("PASS" if f in result else "FAIL", f"envelope.{f} present"))
    has_artifact = any((output / n).is_file() for n in
                       ("analysis_report.md", "quality_checks.json"))
    checks.append(("PASS" if has_artifact else "WARN", "primary artifacts present"))
    for flag, msg in checks:
        print(f"{flag}: {msg}")
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description="统计分析与结果解读 Skill")
    parser.add_argument("command", nargs="?", default="init",
                        choices=["init", "survey", "inspect", "analyze", "check", "build", "selfcheck"])
    parser.add_argument("--input", default="/input")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--output", default="/app/output")
    args = parser.parse_args(argv)

    input_root, work, output = resolve_dirs(args)
    try:
        if args.command == "init":
            cmd_init(args)
        elif args.command == "survey":
            cmd_survey(args)
        elif args.command == "inspect":
            cmd_inspect(args)
        elif args.command == "analyze":
            cmd_analyze(args)
        elif args.command == "check":
            cmd_check(args)
        elif args.command == "build":
            cmd_build(args)
        elif args.command == "selfcheck":
            cmd_selfcheck(args)
    except Exception as exc:  # 兜底：任何异常都落盘合法 result.json，退出码 0
        fail_hard(f"unhandled {exc.__class__.__name__}: {exc}")
        degrade(traceback.format_exc(limit=3).replace("\n", " | "))
        case = load_case(input_root)
        keys = contract_keys(case)
        result = {"case_id": case.get("case_id") or "unknown-case", "status": "input_error"}
        result, _missing = fill_contract(keys, result)
        result["status"] = "input_error"
        result.update({"sources": [], "uncertainty": [],
                       "change_log": list(_STATE["changes"]), "errors": list(_STATE["errors"]),
                       "degradations": list(_STATE["degradations"]), "pending_human": [],
                       "runtime": {"skill_version": VERSION, "task": TASK_LABEL,
                                   "elapsed_ms": int((time.time() - _STATE["started"]) * 1000),
                                   "generated_at": now_iso()}})
        write_json(output / "result.json", result)
        print(json.dumps({"stage": "fatal-fallback", "status": "input_error",
                          "errors": result["errors"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
