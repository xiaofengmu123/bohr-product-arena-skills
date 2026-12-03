#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输入发现与结果骨架落盘（sci-research-collaboration 步骤 0）。

扫描输入目录，容错读取 case.json / task.md 及附加材料，
判定任务类型与参与者，并立即写出：
  - /app/output/result.json  合法结果骨架（含 case_id、status、change_log、runtime 等）
  - /app/work/discovery.json  规范化的输入摘要，供 reconcile.py 与后续步骤使用

仅依赖 Python 标准库；确定性输出；可重复运行。
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

UTF_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB 上限，超限跳过
STATUS_ALLOWED = ("ok", "partial", "insufficient_evidence", "input_error")
TEXT_SUFFIXES = {
    ".json", ".md", ".markdown", ".txt", ".csv", ".tsv", ".yaml", ".yml",
    ".xml", ".html", ".rst", ".py", ".ipynb", ".docx", ".xlsx", ".pptx",
}


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(entry, **kw):
    entry.update(kw)
    entry["at"] = now_iso()
    return entry


def read_text_bytes(path):
    """读取文件文本，容错编码与超限。返回 (text|None, encoding, error|None)。"""
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        return None, None, "read_error: %s" % e
    if len(data) > MAX_FILE_BYTES:
        return None, None, "oversize(%d bytes)" % len(data)
    for enc in UTF_ENCODINGS:
        try:
            return data.decode(enc), enc, None
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace"), "utf-8(replace)", "encoding_fallback"


def load_json(path):
    text, enc, err = read_text_bytes(path)
    if text is None:
        return None, err
    if err and "encoding" in err:
        # 尝试宽松 JSON 解析
        pass
    for candidate in (text, text.lstrip("\ufeff").strip()):
        if not candidate:
            continue
        try:
            return json.loads(candidate), None
        except (json.JSONDecodeError, ValueError) as e:
            last = "json_error: %s" % e
    # 容错：去掉首尾非 JSON 外壳（如 markdown 代码块）
    m = re.search(r"\{.*\}|\[.*\]", text, re.S)
    if m:
        try:
            return json.loads(m.group(0)), None
        except (json.JSONDecodeError, ValueError) as e:
            last = "json_error: %s" % e
    return None, last


def scan_input(input_dir):
    """递归扫描输入目录，返回文件清单。"""
    files = []
    root = Path(input_dir)
    if not root.exists():
        return files, ["input_dir_missing: %s" % input_dir]
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        files.append(p)
    return files, []


def summarize_file(path, files_root):
    p = Path(path)
    rel = os.path.relpath(str(p), str(files_root)).replace("\\", "/")
    suffix = p.suffix.lower()
    item = {
        "path": rel,
        "abs_path": str(p),
        "suffix": suffix,
        "size": p.stat().st_size if p.exists() else 0,
    }
    if suffix in TEXT_SUFFIXES or suffix == "":
        text, enc, err = read_text_bytes(p)
        item["encoding"] = enc
        if err:
            item["read_error"] = err
        elif text is not None:
            item["text_head"] = text[:4000]
            item["text_tail"] = text[-2000:] if len(text) > 4000 else ""
    return item


def extract_case_id(case_data, task_text):
    if isinstance(case_data, dict):
        for key in ("case_id", "id", "challenge_id", "challengeId", "armiId"):
            v = case_data.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if task_text:
        m = re.search(r"(?:challenge_id|case_id|challengeId)\s*[:：]\s*([A-Za-z0-9_.-]+)", task_text)
        if m:
            return m.group(1).strip()
        m = re.search(r"`([A-Za-z0-9_-]{8,64})`", task_text)
        if m:
            return m.group(1)
    return None


def detect_task_type(task_text, case_data):
    """基于关键词打分判定任务类型；返回 (task_type, scores)。"""
    if task_text is None:
        task_text = ""
    if isinstance(case_data, dict):
        blob = json.dumps(case_data, ensure_ascii=False, default=str)
        task_text = task_text + "\n" + blob
    lower = task_text.lower()
    scores = {
        "literature_screening": sum(
            lower.count(k) for k in ("筛选", "文献", "摘要", "纳入", "排除", "screen",
                                     "abstract", "include", "exclude", "prisma", "title")
        ),
        "figure_review": sum(
            lower.count(k) for k in ("配图", "图", "原图", "裁剪", "批注", "审稿", "figure",
                                     "panel", "crop", "slice", "omero", "microscop", "roi")
        ),
    }
    best = max(scores, key=scores.get) if scores else None
    if best is None or scores.get(best, 0) == 0:
        return "generic_handoff", scores
    return best, scores


def extract_participants(case_data, task_text):
    out = []
    if isinstance(case_data, dict):
        for key in ("participants", "collaborators", "members", "authors", "contributors",
                    "合作者", "成员", "reviewers"):
            v = case_data.get(key)
            if isinstance(v, list):
                for x in v:
                    if isinstance(x, str):
                        out.append({"name": x.strip()})
                    elif isinstance(x, dict):
                        name = x.get("name") or x.get("id") or x.get("reviewer")
                        if name:
                            out.append({"name": str(name).strip(), "meta": x})
            elif isinstance(v, dict):
                for k, x in v.items():
                    out.append({"name": str(k).strip(),
                                "meta": x if isinstance(x, dict) else {"value": x}})
            elif isinstance(v, str) and v.strip():
                out.append({"name": v.strip()})
    # 去重保持顺序
    seen, dedup = set(), []
    for x in out:
        key = json.dumps(x, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            dedup.append(x)
    return dedup


def apply_output_contract(result, case_data):
    """原样回填 output_contract 的全部键；缺值给 null/[]，不改名、不删未知键。"""
    if not isinstance(case_data, dict):
        return result, []
    oc = case_data.get("output_contract")
    if not isinstance(oc, dict):
        return result, []
    backfilled = []
    for key in sorted(oc.keys()):
        if key not in result:
            sample = oc[key]
            default = [] if isinstance(sample, list) else ({} if isinstance(sample, dict) else None)
            result[key] = default
            backfilled.append(key)
    return result, backfilled


def build_skeleton(case_id, task_type, files_summary, case_data, task_text, warnings, input_dir):
    sources = [f["path"] for f in files_summary]
    result = {
        "case_id": case_id,
        "status": "insufficient_evidence" if not files_summary else "partial",
        "task_type": task_type,
        "title": None,
        "artifacts": [],
        "evidence_map": [],
        "disagreements": [],
        "decisions": [],
        "contributions": [],
        "sources": sources,
        "uncertainty": [],
        "pending_human": [],
        "limitations": [],
        "change_log": [
            log({"step": "discover", "action": "write_skeleton", "status": "done"}),
        ],
        "runtime": {
            "started_at": now_iso(),
            "seconds": 0.0,
            "model_requests": 0,
        },
        "errors": [],
        "degradations": [],
        "warnings": list(warnings),
    }
    result, backfilled = apply_output_contract(result, case_data)
    if backfilled:
        result["change_log"].append(
            log({"step": "discover", "action": "backfill_output_contract",
                 "keys": backfilled, "status": "done"})
        )
    if not files_summary:
        result["limitations"].append("输入目录无可用材料，status=insufficient_evidence。")
        result["pending_human"].append("请提供两位成员的协作记录或交接材料。")
    if case_data is not None and "__json_error__" in case_data:
        result["degradations"].append("case.json 解析失败，已降级为原始文本。")
    return result


def write_json_atomic(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(str(tmp), str(path))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="发现输入并落盘 result.json 骨架与 discovery.json")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--case-id", default=None, help="覆盖 case_id")
    args = ap.parse_args(argv)

    start = time.time()
    t0 = now_iso()
    input_dir = Path(args.input)
    out_dir = Path(args.output)
    work_dir = Path(args.work)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    files, scan_warnings = scan_input(input_dir)

    case_path = input_dir / "case.json"
    task_path = input_dir / "task.md"
    case_data, case_err = (None, "case.json_missing")
    if case_path.exists():
        case_data, case_err = load_json(case_path)
    task_text, task_enc, task_err = (None, None, "task.md_missing")
    if task_path.exists():
        task_text, task_enc, task_err = read_text_bytes(task_path)

    files_summary = [summarize_file(f, input_dir) for f in files]

    task_type, scores = detect_task_type(task_text, case_data)
    case_id = args.case_id or extract_case_id(case_data, task_text)
    if not case_id:
        seed = json.dumps(files_summary, ensure_ascii=False, default=str)
        case_id = "derived-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]

    participants = extract_participants(case_data, task_text)

    warnings = list(scan_warnings)
    if case_err and "missing" not in str(case_err):
        warnings.append("case.json: %s" % case_err)
    if task_err and "missing" not in str(task_err):
        warnings.append("task.md: %s" % task_err)
    oversize = [f for f in files_summary if f.get("read_error") and "oversize" in f["read_error"]]
    if oversize:
        warnings.append("跳过 %d 个超限文件（>%d 字节）" % (len(oversize), MAX_FILE_BYTES))

    result = build_skeleton(case_id, task_type, files_summary, case_data,
                            task_text, warnings, str(input_dir))
    result["title"] = (case_data or {}).get("title") if isinstance(case_data, dict) else None
    result["runtime"]["seconds"] = round(time.time() - start, 3)
    result["runtime"]["started_at"] = t0

    # 坏 JSON / 坏编码记入 degradations（缺文件不算降级）
    if case_err and "missing" not in str(case_err):
        result["degradations"].append("case.json: %s" % case_err)
    if task_err and "missing" not in str(task_err) and "encoding_fallback" not in str(task_err):
        result["degradations"].append("task.md: %s" % task_err)
    if task_err and "encoding_fallback" in str(task_err):
        result["degradations"].append("task.md: 编码降级为 utf-8(replace)")

    discovery = {
        "case_id": case_id,
        "task_type": task_type,
        "task_type_scores": scores,
        "input_dir": str(input_dir),
        "participants": participants,
        "case_json_summary": _summarize_case(case_data),
        "task_text_head": (task_text or "")[:4000],
        "files": files_summary,
        "warnings": warnings,
        "generated_at": now_iso(),
    }

    try:
        write_json_atomic(out_dir / "result.json", result)
        write_json_atomic(work_dir / "discovery.json", discovery)
    except OSError as e:
        # 写盘失败：降级写最小合法结果
        minimal = {"case_id": case_id, "status": "input_error",
                   "errors": ["write_failed: %s" % e],
                   "runtime": {"seconds": round(time.time() - start, 3)}}
        try:
            write_json_atomic(out_dir / "result.json", minimal)
        except OSError:
            pass
        print(json.dumps(minimal, ensure_ascii=False), file=sys.stderr)
        return 0

    print(json.dumps({"case_id": case_id, "task_type": task_type,
                      "files": len(files), "status": result["status"]},
                     ensure_ascii=False))
    return 0


def _summarize_case(case_data):
    if case_data is None:
        return None
    if isinstance(case_data, dict):
        keys = list(case_data.keys())
        return {"type": "object", "keys": keys[:40],
                "json_error": case_data.get("__json_error__"),
                "n_keys": len(keys)}
    if isinstance(case_data, list):
        return {"type": "list", "length": len(case_data)}
    return {"type": type(case_data).__name__}


if __name__ == "__main__":
    sys.exit(main())
