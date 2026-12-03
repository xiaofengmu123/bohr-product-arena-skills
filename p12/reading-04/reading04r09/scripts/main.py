#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""multi-doc-compare 助手脚本：bootstrap / verify / finalize。

纯标准库实现，确定性运行（无随机成分）。三个子命令：
  bootstrap  扫描 /input，读取 case.json 与 comparison-workorder.json，写 result.json 骨架
  verify     校验 result.json 的结构与契约回填，退出码非 0 表示需修复
  finalize   从 result.json 生成 report.md 与 comparison_matrix.csv 并记录 runtime
"""
import argparse
import calendar
import csv
import json
import os
import sys
import time

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

# ---- 统一字段字典（canonical；references/field-dictionary.md 与其一致）----
FIELD_DICTIONARY = {
    "object": {
        "label": "研究对象",
        "definition": "论文研究的目标对象/系统（如某类吸附材料、降解体系、器件）。",
    },
    "material": {
        "label": "材料/吸附剂",
        "definition": "研究对象使用的材料身份：名称、CAS、纯度、来源、制备方式。",
    },
    "pollutant": {
        "label": "目标物/污染物",
        "definition": "被去除/转化的目标物（染料、重金属、抗生素、有机物等）及浓度。",
    },
    "data_source": {
        "label": "数据来源",
        "definition": "数据/样本来源、样本量、采集与预处理方式、是否含空白与重复。",
    },
    "method": {
        "label": "方法设置",
        "definition": "实验或计算方法、检测手段、仪器与关键设置。",
    },
    "conditions": {
        "label": "实验条件",
        "definition": "pH、温度、剂量、时间、初始浓度、共存物等关键条件。",
    },
    "metric": {
        "label": "评价指标",
        "definition": "报告的指标名称（去除率、吸附容量、速率常数、回收率等）。",
    },
    "units": {
        "label": "单位",
        "definition": "指标的单位（%、mg/g、min^-1、mol/L 等），无量纲记 dimensionless。",
    },
    "metric_definition": {
        "label": "指标口径",
        "definition": "指标计算口径：平衡/动力学、归一化基准、是否扣除空白、误差口径。",
    },
    "budget": {
        "label": "预算/成本",
        "definition": "资源投入：剂量、催化剂负载、成本、能耗、处理量、再生次数。",
    },
    "conclusion": {
        "label": "主要结论",
        "definition": "结论方向（正向/负向/无效）与强度（数值与限定词）的原文表述。",
    },
    "limitation": {
        "label": "局限性",
        "definition": "作者自述或可由条件判定的局限（适用浓度、稳定性、规模化等）。",
    },
}

COMPARABILITY_DIMENSIONS = ["task", "metric", "units", "material", "pollutant", "budget"]

# 维度与字段的映射（用于可比性判定时提示需要哪些字段）
DIMENSION_FIELDS = {
    "task": ["object", "metric"],
    "metric": ["metric", "metric_definition"],
    "units": ["units"],
    "material": ["material"],
    "pollutant": ["pollutant"],
    "budget": ["budget"],
}

CELL_STATUSES = ("reported", "not_reported", "source_conflict", "extraction_failed")
VERDICTS = ("consistent", "partially_consistent", "conflicting", "not_comparable", "insufficient_evidence")


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_text_loose(path):
    """utf-8-sig 容错读取文本文件，返回 (str|None, error|None)。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        if len(raw) > MAX_FILE_BYTES:
            return None, "too_large"
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                return raw.decode(enc), None
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace"), "fallback_decode"
    except OSError as exc:
        return None, str(exc)


def read_json_loose(path):
    """容错读取 JSON，返回 (data|None, error|None)。"""
    text, err = read_text_loose(path)
    if err == "too_large":
        return None, "too_large"
    if text is None:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:
        # 容错：剥离 BOM 后重试
        try:
            return json.loads(text.lstrip("\ufeff")), None
        except (ValueError, TypeError) as exc2:
            return None, f"bad_json: {exc2}"


def is_pdf(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


def is_image(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
        return head[:4] == b"\x89PNG" or head[:3] == b"\xff\xd8\xff"
    except OSError:
        return False


def classify(path):
    name = os.path.basename(path).lower()
    if is_pdf(path):
        return "pdf"
    if is_image(path):
        return "image"
    if name.endswith((".md", ".txt", ".tex")):
        return "text"
    if name.endswith(".json"):
        return "json"
    if name.endswith((".csv", ".tsv")):
        return "table"
    return "other"


def discover_files(input_dir):
    """递归扫描输入目录，返回按类型分组的相对路径列表与分类详情。"""
    files = {"pdf": [], "image": [], "text": [], "json": [], "table": [], "other": []}
    details = []
    if not os.path.isdir(input_dir):
        return files, details
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            kind = classify(full)
            if size > MAX_FILE_BYTES:
                details.append({"path": rel, "type": kind, "size": size, "skipped": "too_large"})
                continue
            files[kind].append(rel)
            details.append({"path": rel, "type": kind, "size": size})
    return files, details


def find_json(input_dir, candidates):
    """在 input_dir 下递归查找指定文件名的 JSON，返回第一个匹配的绝对路径。"""
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            if name.lower() in candidates:
                return os.path.join(root, name)
    return None


def load_case(input_dir):
    """读取 case.json 与 comparison-workorder.json（容错），返回 (case_id, contract, workorder, errors, degs)。"""
    errors, degs = [], []
    case_id, contract = None, None
    workorder = None

    case_path = find_json(input_dir, {"case.json"})
    if case_path:
        data, err = read_json_loose(case_path)
        if err:
            errors.append(f"case.json: {err}")
            degs.append("input_error")
        elif isinstance(data, dict):
            case_id = data.get("case_id") or data.get("id") or data.get("caseId")
            contract = data.get("output_contract")
            if contract is None:
                contract = {"answer": None}
            if not isinstance(contract, dict):
                contract = {"answer": None}
    else:
        degs.append("missing_case_json")

    wo_path = find_json(input_dir, {"comparison-workorder.json", "workorder.json", "order.json"})
    if wo_path:
        data, err = read_json_loose(wo_path)
        if err:
            errors.append(f"workorder: {err}")
            degs.append("workorder_bad_json")
        elif isinstance(data, dict):
            workorder = data
            if case_id is None:
                case_id = data.get("case_id") or data.get("id")
    else:
        degs.append("missing_workorder")

    if case_id is None:
        case_id = "unknown-case"
        degs.append("missing_case_id")
    return str(case_id), contract, workorder, errors, degs


def default_value(v):
    if isinstance(v, dict):
        return {}
    if isinstance(v, list):
        return []
    return None


def empty_comparison():
    return {
        "research_question": None,
        "field_definitions": {k: dict(v) for k, v in FIELD_DICTIONARY.items()},
        "documents": [],
        "matrix": {"columns": list(FIELD_DICTIONARY.keys()), "rows": []},
        "comparability": {
            "dimensions": list(COMPARABILITY_DIMENSIONS),
            "checks": [],
            "noncomparable": [],
            "unreported": [],
        },
        "consistency": {"judgments": [], "conflicts": []},
        "synthesis": {"allowed": None, "blocked_reasons": [], "notes": []},
    }


def build_skeleton(case_id, contract, workorder, files, errors, degs):
    t = now_iso()
    skel = {
        "case_id": case_id,
        "status": "partial",
        "research_question": None,
        "comparison": empty_comparison(),
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "limitations": [],
        "errors": list(errors),
        "degradations": list(degs),
        "change_log": [
            {"time": t, "content": "bootstrap 写入合法 partial 骨架", "reason": "Step 0"}
        ],
        "runtime": {"started_at": t, "seconds": 0, "model_requests": 0},
    }
    # output_contract 全部字段原样回填到顶层；与 canonical 字段同名的键保留 canonical
    # 填充值（它们正是该契约字段的已填版本），其余键缺值默认 null/[]。
    for key, val in (contract or {}).items():
        if key not in skel:
            skel[key] = default_value(val)
    # workorder 携带研究问题与文档清单时，预填（供 Agent 省去查找）
    if isinstance(workorder, dict):
        if skel.get("research_question") is None and workorder.get("research_question"):
            skel["research_question"] = workorder["research_question"]
        for doc in workorder.get("documents") or []:
            if isinstance(doc, dict):
                skel["comparison"]["documents"].append({
                    "source_document_id": doc.get("source_document_id") or doc.get("id"),
                    "source_file": doc.get("source_file") or doc.get("path") or doc.get("file"),
                    "title": doc.get("title"),
                })
    return skel


def cmd_bootstrap(args):
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    files, details = discover_files(args.input)
    case_id, contract, workorder, errors, degs = load_case(args.input)

    # 没有可用材料时诚实降级
    status = "partial"
    if not files["pdf"] and not files["image"] and not files["text"] and not files["table"]:
        if errors:
            status = "input_error"
        else:
            status = "insufficient_evidence"
        degs.append("no_usable_material" if status != "input_error" else "input_error")

    skel = build_skeleton(case_id, contract, workorder, files, errors, degs)
    skel["status"] = status

    # 附带文件清单供 Agent 直接使用
    skel["_discovered"] = {"pdf": files["pdf"], "image": files["image"],
                           "text": files["text"], "table": files["table"]}

    result_path = os.path.join(args.output, "result.json")
    write_json(result_path, skel)

    manifest = {
        "case_id": case_id,
        "output_contract": contract,
        "workorder": workorder,
        "files": details,
        "written_at": now_iso(),
    }
    write_json(os.path.join(args.work, "manifest.json"), manifest)
    print(f"bootstrap: case_id={case_id} status={status} files={len(details)}")
    print(f"  result -> {result_path}")
    return 0


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def validate_result(result, contract):
    """返回问题列表（空列表 = 通过）。结构、契约与证据缺漏均记问题。"""
    problems = []
    if not isinstance(result, dict):
        return ["result.json 不是对象"]

    for key in ("case_id", "status", "comparison", "sources", "uncertainty", "change_log"):
        if key not in result:
            problems.append(f"缺顶层字段 {key}")
    if result.get("case_id") in (None, ""):
        problems.append("case_id 为空")
    if result.get("status") not in STATUSES:
        problems.append(f"status 非法: {result.get('status')}")

    # output_contract 回填
    for key in (contract or {}):
        if key not in result:
            problems.append(f"output_contract 字段缺失: {key}")

    comp = result.get("comparison")
    if isinstance(comp, dict):
        matrix = comp.get("matrix") or {}
        rows = matrix.get("rows") or []
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                problems.append(f"matrix.rows[{i}] 不是对象")
                continue
            if not row.get("source_document_id"):
                problems.append(f"matrix.rows[{i}] 缺 source_document_id")
            cells = row.get("cells") or {}
            for col, cell in cells.items():
                if not isinstance(cell, dict):
                    problems.append(f"rows[{i}].cells.{col} 不是对象")
                    continue
                if cell.get("status") == "reported":
                    ev = cell.get("evidence") or {}
                    if not ev.get("quote"):
                        problems.append(f"rows[{i}].cells.{col} reported 但缺逐字 quote")
        checks = (comp.get("comparability") or {}).get("checks") or []
        if len(checks) < len(COMPARABILITY_DIMENSIONS):
            problems.append("comparability.checks 未覆盖全部六维")
    else:
        problems.append("comparison 不是对象")

    for j, src in enumerate(result.get("sources") or []):
        if not isinstance(src, dict):
            problems.append(f"sources[{j}] 不是对象")
            continue
        if not src.get("quote"):
            problems.append(f"sources[{j}] 缺逐字 quote")

    if not isinstance(result.get("uncertainty"), dict):
        problems.append("uncertainty 不是对象")
    return problems


def cmd_verify(args):
    result_path = os.path.join(args.output, "result.json")
    if not os.path.isfile(result_path):
        print(f"verify: FAIL (缺 {result_path})")
        return 1
    result, err = read_json_loose(result_path)
    if err:
        print(f"verify: FAIL ({err})")
        return 1
    contract = None
    case_path = find_json(args.input, {"case.json"})
    if case_path:
        data, _ = read_json_loose(case_path)
        if isinstance(data, dict):
            contract = data.get("output_contract")
    problems = validate_result(result, contract or {})
    if problems:
        for p in problems:
            print(f"verify: [problem] {p}")
        print(f"verify: FAIL ({len(problems)} problem(s))")
        return 1
    print("verify: PASS")
    return 0


def render_report(result):
    comp = result.get("comparison") or {}
    matrix = comp.get("matrix") or {}
    rows = matrix.get("rows") or []
    lines = []
    lines.append(f"# 比较复核报告 — {result.get('case_id')}")
    lines.append("")
    lines.append(f"- 状态：`{result.get('status')}`")
    lines.append(f"- 研究问题：{result.get('research_question') or '（未填写）'}")
    lines.append(f"- 文档数：{len(rows)}；字段数：{len(matrix.get('columns') or [])}")
    lines.append("")
    lines.append("## 1. 统一字段与覆盖")
    lines.append("")
    fields = comp.get("field_definitions") or {}
    if fields:
        for k in matrix.get("columns") or []:
            if k in fields:
                lines.append(f"- **{k}**（{fields[k].get('label')}）：{fields[k].get('definition')}")
    lines.append("")
    lines.append("## 2. 逐文档取值（值 | 单位 | 口径 | 定位）")
    lines.append("")
    for row in rows:
        sid = row.get("source_document_id")
        title = row.get("title") or row.get("source_file") or sid
        lines.append(f"### {sid} — {title}")
        for col in matrix.get("columns") or []:
            cell = (row.get("cells") or {}).get(col)
            if not isinstance(cell, dict):
                continue
            status = cell.get("status", "not_reported")
            if status == "not_reported":
                lines.append(f"- {col}：_未报告_")
                continue
            val = cell.get("value")
            unit = cell.get("unit")
            lines.append(f"- {col}：`{val}` {('（' + unit + '）') if unit else ''}")
            if cell.get("metric_definition"):
                lines.append(f"  - 口径：{cell['metric_definition']}")
            ev = cell.get("evidence") or {}
            if ev.get("locator") or ev.get("quote"):
                lines.append(f"  - 证据：`{ev.get('locator')}` → “{ev.get('quote')}”")
    lines.append("")
    lines.append("## 3. 可比性判定")
    lines.append("")
    checks = (comp.get("comparability") or {}).get("checks") or []
    for c in checks:
        verdict = "可比" if c.get("comparable") else ("子集可比" if c.get("comparable_subset") else "不可比/未报告")
        lines.append(f"- {c.get('dimension')}：{verdict} — {c.get('reason') or ''}")
    lines.append("")
    lines.append("## 4. 一致性判定")
    lines.append("")
    for j in (comp.get("consistency") or {}).get("judgments") or []:
        lines.append(f"- {j.get('metric') or j.get('aspect')}：`{j.get('verdict')}` 归因={j.get('attribution')} — {j.get('explanation') or ''}")
    conflicts = (comp.get("consistency") or {}).get("conflicts") or []
    if conflicts:
        lines.append("")
        lines.append("### 冲突记录")
        for cf in conflicts:
            lines.append(f"- {cf.get('aspect')}: {cf.get('detail') or cf}")
    lines.append("")
    lines.append("## 5. 待人工与限制")
    lines.append("")
    if result.get("pending_human"):
        for p in result["pending_human"]:
            lines.append(f"- [人工] {p}")
    if result.get("limitations"):
        for li in result["limitations"]:
            lines.append(f"- [限制] {li}")
    if result.get("degradations"):
        for d in result["degradations"]:
            lines.append(f"- [降级] {d}")
    if not (result.get("pending_human") or result.get("limitations") or result.get("degradations")):
        lines.append("- 无")
    return "\n".join(lines) + "\n"


def render_matrix_csv(result):
    comp = result.get("comparison") or {}
    matrix = comp.get("matrix") or {}
    columns = matrix.get("columns") or []
    rows = matrix.get("rows") or []
    buf = []
    header = ["source_document_id", "title", "field", "label", "value", "unit",
              "metric_definition", "status", "locator", "quote"]
    buf.append(header)
    fields = comp.get("field_definitions") or {}
    for row in rows:
        sid = row.get("source_document_id") or ""
        title = row.get("title") or row.get("source_file") or ""
        cells = row.get("cells") or {}
        for col in columns:
            cell = cells.get(col) or {}
            ev = cell.get("evidence") or {}
            buf.append([
                sid, title, col, fields.get(col, {}).get("label", ""),
                cell.get("value", ""), cell.get("unit", ""),
                cell.get("metric_definition", ""), cell.get("status", "not_reported"),
                ev.get("locator", ""), ev.get("quote", ""),
            ])
    out = []
    for r in buf:
        out.append(r)
    return out


def cmd_finalize(args):
    result_path = os.path.join(args.output, "result.json")
    if not os.path.isfile(result_path):
        print("finalize: FAIL (无 result.json，先 bootstrap)")
        return 1
    result, err = read_json_loose(result_path)
    if err:
        print(f"finalize: FAIL ({err})")
        return 1
    os.makedirs(args.output, exist_ok=True)

    rt = result.setdefault("runtime", {})
    started = rt.get("started_at") or now_iso()
    rt["started_at"] = started
    try:
        started_t = calendar.timegm(time.strptime(started, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, OverflowError):
        started_t = time.time()
    rt["seconds"] = max(0, int(time.time() - started_t))

    # 把骨架里临时发现的清单移除，避免污染正式产物
    result.pop("_discovered", None)

    report = render_report(result)
    with open(os.path.join(args.output, "report.md"), "w", encoding="utf-8") as fh:
        fh.write(report)

    rows = render_matrix_csv(result)
    csv_path = os.path.join(args.output, "comparison_matrix.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerows(rows)

    result["change_log"] = list(result.get("change_log") or []) + [
        {"time": now_iso(), "content": "finalize 生成 report.md 与 comparison_matrix.csv", "reason": "Step 3"}
    ]
    write_json(result_path, result)
    print(f"finalize: report.md + comparison_matrix.csv ({len(rows) - 1} 单元格行)")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="main.py", description="多文档比较助手")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_io(p):
        p.add_argument("--input", default=DEFAULT_INPUT)
        p.add_argument("--output", default=DEFAULT_OUTPUT)
        p.add_argument("--work", default=DEFAULT_WORK)

    p_boot = sub.add_parser("bootstrap", help="扫描输入并写 result.json 骨架")
    add_io(p_boot)

    p_verify = sub.add_parser("verify", help="校验 result.json")
    p_verify.add_argument("--input", default=DEFAULT_INPUT)
    p_verify.add_argument("--output", default=DEFAULT_OUTPUT)

    p_fin = sub.add_parser("finalize", help="生成报告与 CSV 并落盘")
    add_io(p_fin)

    args = parser.parse_args(argv)
    if args.cmd == "bootstrap":
        return cmd_bootstrap(args)
    if args.cmd == "verify":
        return cmd_verify(args)
    if args.cmd == "finalize":
        return cmd_finalize(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
