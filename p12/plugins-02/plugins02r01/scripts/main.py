#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""科研协作插件生成器（Skill 入口）。

职责：发现 /input 下的案例材料 -> 立即落盘一版结果骨架 -> 解析并抽取证据 ->
生成可运行的 DSH 协作插件与样例/README -> 写最终 result.json。

仅依赖 Python 标准库。相同输入产生相同的分析内容（时间戳只写入 runtime 与
change_log 的元数据字段，不影响确定性结论）。退出码语义：
  0 = 已写出合法 result.json（status 可为 partial / insufficient_evidence）
  2 = 参数或环境错误（仍尝试写最小合法 result.json）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timezone

try:
    import plugin_gen as PG
except ImportError:  # 允许以目录形式或打包后运行
    try:
        from . import plugin_gen as PG
    except ImportError:
        PG = None

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单材料文件上限 2MB

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"

# 结果包中的输出契约字段：题目未给出显式 output_contract，故按交付要求与评分维度定义。
CONTRACT_FIELDS = [
    "case_id", "title", "pattern", "parties", "handoff_artifact", "friction",
    "plugin", "deliverables", "scoring", "sources", "uncertainty",
    "pending_human", "errors", "degradations", "change_log", "runtime",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path: str):
    """UTF-8(-sig) 优先，坏编码降级为 latin-1，返回 (text, degradation|None)。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, f"无法读取 {os.path.basename(path)}: {exc}"
    if len(raw) > MAX_FILE_BYTES:
        return None, f"文件 {os.path.basename(path)} 超过 {MAX_FILE_BYTES} 字节，已跳过"
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "文件存在无法识别编码，已按替换符读取"


def _brace_span(text: str):
    """返回第一个平衡 JSON 对象的 (start, end)；失败返回 None。"""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return start, i + 1
    return None


def load_json_tolerant(path: str):
    """容错 JSON 解析，返回 (data, degradations)。失败时返回 ({}, [..]) 不崩溃。"""
    text, deg = read_text(path)
    degradations = [deg] if deg else []
    if text is None:
        return {}, degradations
    candidates = [text]
    if text.lstrip().startswith("{") or text.lstrip().startswith("["):
        span = _brace_span(text)
        if span:
            candidates.append(text[span[0]:span[1]])
    last_err = None
    for cand in candidates:
        try:
            return json.loads(cand), degradations
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    degradations.append(
        f"{os.path.basename(path)} 不是合法 JSON（{last_err}），按空对象继续处理"
    )
    return {}, degradations


def discover_inputs(input_dir: str):
    """扫描输入目录，不假设固定文件名；返回 (case_path, case_data,
    case_degradations, task_path, task_text, task_degradation, extra_files)。"""
    case_path = None
    case_data = {}
    case_degs = []
    task_path = None
    task_text = ""
    task_deg = None
    extra_files = []

    if not os.path.isdir(input_dir):
        return case_path, case_data, case_degs, task_path, task_text, task_deg, extra_files

    names = sorted(os.listdir(input_dir))
    # case.json 优先，其次任何含 case 的 .json
    for pref in ("case.json", "case", "input"):
        if pref in names:
            case_path = os.path.join(input_dir, pref)
            break
    if case_path is None:
        for n in names:
            if n.lower().endswith(".json") and "case" in n.lower():
                case_path = os.path.join(input_dir, n)
                break

    for n in names:
        if n.lower() == "task.md":
            task_path = os.path.join(input_dir, n)
            break
    if task_path is None:
        for n in names:
            if n.lower().endswith(".md") and "task" in n.lower():
                task_path = os.path.join(input_dir, n)
                break

    if case_path and os.path.isfile(case_path):
        case_data, case_degs = load_json_tolerant(case_path)
    if task_path and os.path.isfile(task_path):
        task_text, task_deg = read_text(task_path)

    for n in names:
        full = os.path.join(input_dir, n)
        if os.path.isfile(full) and full not in (case_path, task_path):
            if n.lower().endswith((".json", ".md", ".csv", ".txt", ".yaml", ".yml")):
                extra_files.append(full)
            else:
                extra_files.append(full)
    return case_path, case_data, case_degs, task_path, task_text, task_deg, extra_files


def _first_text(*vals):
    for v in vals:
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (list, tuple)):
            for item in v:
                if isinstance(item, str) and item.strip():
                    return item.strip()
    return ""


def _case_id(case_data, task_text, case_path):
    for key in ("case_id", "challenge_id", "id"):
        v = case_data.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)):
            return str(v)
    m = re.search(r"challenge_id[:\s`\"']+([A-Za-z0-9._-]+)", task_text)
    if m:
        return m.group(1)
    m = re.search(r"case[:\s`\"']+([A-Za-z0-9._-]+)", task_text)
    if m:
        return m.group(1)
    if case_path:
        return os.path.basename(case_path).split(".")[0] or "unknown"
    return "unknown"


def extract_case(case_data, task_text):
    """把任意结构的 case.json 归一化为一个 canonical dict。保留未知字段不丢弃。"""
    content = _first_text(
        case_data.get("content"),
        case_data.get("description"),
        case_data.get("scenario"),
        case_data.get("abstract"),
        task_text,
    )
    title = _first_text(case_data.get("title"), case_data.get("name"), case_data.get("task"))
    # 保留输出契约（若题目提供了），原样回填
    contract = case_data.get("output_contract") or case_data.get("outputContract") or {}
    if isinstance(contract, dict):
        contract = dict(contract)
    return {
        "title": title,
        "content": content,
        "parties": case_data.get("parties") or case_data.get("roles") or case_data.get("members") or [],
        "handoff_artifact": _first_text(
            case_data.get("handoff_artifact"), case_data.get("artifact"),
            case_data.get("handoff"), case_data.get("shared_material")),
        "friction": _first_text(
            case_data.get("friction"), case_data.get("problem"),
            case_data.get("pain_point"), case_data.get("difficulty")),
        "extra_contract": contract,
    }


def build_sources(case_path, case_data, case_degs, task_path, task_text, task_deg):
    """证据溯源：每条证据带 locator + 逐字 quote（截断到合理长度）。"""
    sources = []
    if case_path and os.path.isfile(case_path):
        raw, _ = read_text(case_path)
        if raw:
            quote = raw.strip()
            if len(quote) > 1500:
                quote = quote[:1500] + "…"
            sources.append({"locator": "case.json#root", "quote": quote})
    if task_path and os.path.isfile(task_path) and task_text:
        quote = task_text.strip()
        if len(quote) > 1500:
            quote = quote[:1500] + "…"
        sources.append({"locator": "task.md#whole", "quote": quote})
    # 结构化字段级别的引用
    for key in ("title", "content", "parties", "handoff_artifact", "friction"):
        v = case_data.get(key)
        if isinstance(v, str) and v.strip():
            sources.append({"locator": f"case.json#{key}", "quote": v.strip()[:400]})
    return sources


def write_skeleton(out_dir, case_id, errors, degradations):
    """最早落盘的最小合法结果骨架：任何后续异常都不留空产物。"""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "result.json")
    if os.path.exists(path):
        return path  # 不覆盖已有版本（骨架/增量改进原则）
    skeleton = {
        "case_id": case_id,
        "status": STATUS_PARTIAL,
        "title": "",
        "pattern": None,
        "parties": [],
        "handoff_artifact": "",
        "friction": "",
        "plugin": None,
        "deliverables": {},
        "scoring": {},
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": list(errors),
        "degradations": list(degradations),
        "change_log": [{"ts": _now_iso(), "action": "skeleton_written",
                        "detail": "在分析开始前落盘最小合法结果骨架"}],
        "runtime": {"started_at": _now_iso(), "finished_at": None, "seconds": None,
                    "python_version": sys.version.split()[0]},
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(skeleton, fh, ensure_ascii=False, indent=2)
    return path


def _plugin_missing():
    return {
        "name": "research-collab-plugin",
        "kind": "skill",
        "entry": "SKILL.md",
        "operation": None,
        "note": "plugin_gen 模块不可用，未生成插件实现",
    }


def compute_status(errors, degradations, case, pattern, plugin):
    if errors and not case["content"] and not case["title"]:
        return STATUS_INPUT_ERROR
    if not case["content"] and not case["title"]:
        return STATUS_INSUFFICIENT
    if plugin and plugin.get("operation"):
        if errors:
            return STATUS_PARTIAL
        return STATUS_OK
    return STATUS_PARTIAL


def write_result(out_dir, case_id, case, pattern, parties, plugin, deliverables,
                 scoring, sources, uncertainty, pending_human, errors, degradations,
                 change_log_extra, started_at, started_ts):
    status = compute_status(errors, degradations, case, pattern, plugin)
    # 回填题目可能提供的 output_contract 字段（不覆盖内部字段）
    result = {}
    for key in case.get("extra_contract") or {}:
        result[key] = case["extra_contract"][key]
    result.update({
        "case_id": case_id,
        "status": status,
        "title": case["title"],
        "pattern": pattern,
        "parties": parties,
        "handoff_artifact": case["handoff_artifact"],
        "friction": case["friction"],
        "plugin": plugin or _plugin_missing(),
        "deliverables": deliverables,
        "scoring": scoring,
        "sources": sources,
        "uncertainty": uncertainty,
        "pending_human": pending_human,
        "errors": errors,
        "degradations": degradations,
        "change_log": ([{"ts": _now_iso(), "action": "skeleton_written",
                         "detail": "在分析开始前落盘最小合法结果骨架"}]
                       + change_log_extra),
        "runtime": {"started_at": started_at, "finished_at": _now_iso(),
                    "seconds": round(time.time() - started_ts, 3),
                    "python_version": sys.version.split()[0]},
    })
    path = os.path.join(out_dir, "result.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    return path, status


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(description="科研协作插件生成器")
    ap.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 /input）")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 /app/work）")
    ap.add_argument("--skeleton-only", action="store_true",
                    help="只写结果骨架（用于前 3 分钟兜底）")
    args = ap.parse_args(argv)

    started_at = _now_iso()
    started_ts = time.time()
    errors = []
    degradations = []
    out_dir = args.output
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    if not os.path.isdir(args.input):
        errors.append(f"输入目录不存在：{args.input}")
        # 仍写骨架
        write_skeleton(out_dir, "unknown", errors, degradations)
        if args.skeleton_only:
            print(json.dumps({"case_id": "unknown", "status": STATUS_INPUT_ERROR},
                             ensure_ascii=False))
            return 0
        # 空输入 -> insufficient_evidence，退出码 0
        path, status = write_result(
            out_dir, "unknown",
            {"title": "", "content": "", "parties": [], "handoff_artifact": "",
             "friction": "", "extra_contract": {}},
            None, [], None, {}, {}, [], [],
            ["输入目录不存在或为空，无法获得协作案例材料"],
            errors, degradations, [], started_at, started_ts)
        print(json.dumps({"case_id": "unknown", "status": status,
                          "result": path}, ensure_ascii=False))
        return 0

    case_path, case_data, case_degs, task_path, task_text, task_deg, extra_files = \
        discover_inputs(args.input)
    degradations.extend(case_degs)
    if task_deg:
        degradations.append(task_deg)

    case = extract_case(case_data, task_text)
    case_id = _case_id(case_data, task_text, case_path)
    if case_id == "unknown":
        degradations.append("未能从输入中确定 case_id，使用占位符 'unknown'")

    # 1) 前 3 分钟兜底：先写骨架
    skeleton_path = write_skeleton(out_dir, case_id, errors, degradations)
    if args.skeleton_only:
        print(json.dumps({"case_id": case_id, "status": STATUS_PARTIAL,
                          "skeleton": skeleton_path}, ensure_ascii=False))
        return 0

    change_log = []
    uncertainty = []
    pending_human = []
    scoring = {}
    pattern = None
    parties = []
    plugin = None
    deliverables = {}

    has_material = bool(case["content"] or case["title"])

    # 2) 模式识别（仅在有真实材料时进行；缺材料不推断、不生成）
    if has_material and PG is None:
        errors.append("plugin_gen 模块缺失，无法生成插件实现")
        change_log.append({"ts": _now_iso(), "action": "analysis_failed",
                           "detail": "plugin_gen 不可用"})
    elif has_material and PG is not None:
        try:
            pattern = PG.detect_pattern(case["content"], case_data)
            parties = PG.infer_parties(case["content"], case["parties"], pattern)
            change_log.append({"ts": _now_iso(), "action": "pattern_detected",
                               "detail": f"识别协作模式：{pattern}"})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"模式识别失败：{exc}")
            traceback.print_exc()

    # 3) 生成插件与配套产物（缺材料时不生成，避免伪造内容）
    if has_material and PG is not None and pattern:
        try:
            gen = PG.generate(
                out_dir=out_dir, case_id=case_id, case=case, pattern=pattern,
                parties=parties, sources=build_sources(
                    case_path, case_data, case_degs, task_path, task_text, task_deg),
                extra_files=extra_files)
            plugin = gen["plugin"]
            deliverables = gen["deliverables"]
            scoring = gen["scoring"]
            uncertainty.extend(gen.get("uncertainty", []))
            pending_human.extend(gen.get("pending_human", []))
            degradations.extend(gen.get("degradations", []))
            change_log.append({"ts": _now_iso(), "action": "artifacts_generated",
                               "detail": "已生成插件、样例、README、设计说明与证据映射"})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"插件生成失败：{exc}")
            traceback.print_exc()
            plugin = _plugin_missing()
            deliverables = {"error": str(exc)}
    else:
        plugin = _plugin_missing()
        if not has_material:
            plugin["note"] = "案例材料不足，未生成插件实现（不编造）"

    if not has_material:
        status_reason = "案例材料为空，无法确定协作环节"
        uncertainty.append(status_reason)
        pending_human.append(status_reason)

    # 实际使用 / 实际改善 必须由真实证据支撑，缺证据时如实标注，绝不编造
    if "actual_use" not in scoring and has_material:
        pending_human.append(
            "「真实使用与科研收益」需实际合作者的批注、修订记录或共同产物作证；"
            "输入中未见此类材料，故不虚构使用情况，标注为待补充")

    # 4) 写最终 result.json
    path, status = write_result(
        out_dir, case_id, case, pattern, parties, plugin, deliverables, scoring,
        build_sources(case_path, case_data, case_degs, task_path, task_text, task_deg),
        uncertainty, pending_human, errors, degradations, change_log, started_at, started_ts)

    print(json.dumps({"case_id": case_id, "status": status, "pattern": pattern,
                      "result": path, "deliverables": deliverables},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        # 兜底：任何未捕获异常也尽量留一份合法结果
        traceback.print_exc()
        sys.exit(2)
