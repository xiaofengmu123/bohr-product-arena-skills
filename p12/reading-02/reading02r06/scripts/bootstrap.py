#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 输入发现 + result.json 骨架 + manifest.json / plan.json 中间表示。

用法:
  python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work [--now ISO]

行为:
  1. 递归扫描 /input，按魔数识别 PDF/图片/Office/文本，单文件 >2MB 跳过并记录。
  2. 读取 case.json（utf-8-sig 容错）与 task.md，解析 case_id 与 output_contract。
  3. 写 result.json 骨架（partial + 全部契约字段缺省 + sources/uncertainty/pending_human/change_log）。
  4. 写 manifest.json（文件清单）与 plan.json（字段/图表解析计划）。
  5. 缺 case.json / 坏 JSON / 空材料 时降级为 input_error / insufficient_evidence，仍写合法产物。

退出码: 0 成功；1 致命（连输出目录都无法写时尽力落最小产物）。
仅标准库；确定性：文件排序固定、JSON 键序稳定；--now 可注入固定时间便于复现。
"""

import argparse
import hashlib
import json
import os
import platform
import sys

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB，超限跳过


def _reconfigure_stdio():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
CONTRACT_FALLBACK = ["answer"]
LIST_HINT = (
    "sources", "values", "points", "data", "series", "results", "items",
    "errors", "list", "array", "entries", "rows", "records", "answers",
    "extractions", "figures", "tables", "notes", "warnings",
)
LIST_SUFFIX = (
    "s", "list", "array", "values", "points", "series", "items", "results",
    "entries", "rows", "records", "errors", "warnings", "notes", "figures",
    "tables", "sources", "answers", "extractions", "datasets", "samples",
)


def now_iso(now_override=None):
    if now_override:
        return str(now_override)
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def read_text(path):
    """按 utf-8-sig -> utf-8 -> gb18030 -> latin-1 顺序容错读取，返回 (text, encoding, had_error)。"""
    raw = read_bytes(path)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc, False
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)", True


def sniff_kind(head, name):
    """按魔数/扩展名判断文件类型。head 为文件前 16 字节。"""
    name_l = name.lower()
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "image"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image"
    if head.startswith(b"BM"):
        return "image"
    if head.startswith(b"PK\x03\x04"):
        if name_l.endswith(".xlsx") or name_l.endswith(".xlsm"):
            return "table"
        if name_l.endswith((".docx", ".pptx")):
            return "office"
        return "archive"
    if name_l.endswith(".csv") or name_l.endswith(".tsv"):
        return "table"
    if name_l.endswith((".txt", ".md", ".json", ".yaml", ".yml", ".xml", ".html", ".htm")):
        return "text"
    # 兜底：以文本可解码则视为 text，否则 unknown
    try:
        head.decode("utf-8")
        return "text"
    except (UnicodeDecodeError, UnicodeError):
        return "unknown"


def scan_input(input_dir):
    """递归扫描，返回 (files, skipped)。files 每项含 relpath/abspath/kind/size/sha256。"""
    files = []
    skipped = []
    if not os.path.isdir(input_dir):
        return files, [{"relpath": "<input>", "reason": "input_dir_missing"}]
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        for name in sorted(names):
            abspath = os.path.join(root, name)
            relpath = os.path.relpath(abspath, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(abspath)
            except OSError as exc:
                skipped.append({"relpath": relpath, "reason": "stat_failed: %s" % exc})
                continue
            if size > MAX_FILE_BYTES:
                skipped.append({"relpath": relpath, "size": size, "reason": "oversize"})
                continue
            head = b""
            try:
                with open(abspath, "rb") as f:
                    head = f.read(16)
            except OSError as exc:
                skipped.append({"relpath": relpath, "reason": "read_failed: %s" % exc})
                continue
            kind = sniff_kind(head, name)
            sha = None
            if size <= MAX_FILE_BYTES:
                try:
                    raw = read_bytes(abspath)
                    sha = hashlib.sha256(raw).hexdigest()
                except OSError:
                    sha = None
            files.append({
                "relpath": relpath,
                "abspath": abspath,
                "name": name,
                "kind": kind,
                "size": size,
                "sha256": sha,
            })
    return files, skipped


def load_case_json(files, input_dir):
    """返回 (case_obj, errors, degradations, found)。case.json 缺失/坏 JSON 时返回 None 与记录。"""
    errors = []
    degradations = []
    found = False
    case_obj = None
    case_path = None
    for f in files:
        if f["name"] in ("case.json",):
            case_path = f["abspath"]
            found = True
            break
    if not case_path:
        # 允许文件名大小写差异或 .JSON
        for f in files:
            if f["name"].lower() == "case.json":
                case_path = f["abspath"]
                found = True
                break
    if not found:
        errors.append({"stage": "bootstrap", "kind": "missing_case_json",
                       "detail": "/input 下未找到 case.json"})
        return None, errors, degradations, False
    text, enc, bad_enc = read_text(case_path)
    if bad_enc:
        degradations.append({"stage": "bootstrap", "kind": "bad_encoding",
                             "detail": "case.json 用 %s 容错解码" % enc})
    try:
        case_obj = json.loads(text)
    except ValueError as exc:
        errors.append({"stage": "bootstrap", "kind": "bad_json",
                       "detail": "case.json 解析失败: %s" % exc})
        return None, errors, degradations, True
    if not isinstance(case_obj, dict):
        errors.append({"stage": "bootstrap", "kind": "bad_json",
                       "detail": "case.json 顶层不是对象"})
        return None, errors, degradations, True
    return case_obj, errors, degradations, True


def extract_case_id(case_obj):
    if isinstance(case_obj, dict):
        for key in ("case_id", "caseId", "id", "armiId"):
            v = case_obj.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, (int, float)):
                return str(v)
    return "unknown"


def extract_contract(case_obj):
    """返回 (fields, raw)。支持 dict/list/缺失，去重保序，缺省 ['answer']。"""
    raw = None
    fields = []
    if isinstance(case_obj, dict):
        raw = case_obj.get("output_contract")
        oc = raw
        if isinstance(oc, dict):
            fields = list(oc.keys())
        elif isinstance(oc, list):
            for item in oc:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict):
                    for k in ("name", "key", "field", "id"):
                        if k in item and item[k] not in (None, ""):
                            fields.append(str(item[k]))
                            break
    seen = set()
    out = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            out.append(f)
    if not out:
        out = list(CONTRACT_FALLBACK)
    return out, raw


def default_for_field(name, raw):
    """按契约类型提示或键名给出缺省值：列表类 -> []，其余 -> None。"""
    if isinstance(raw, dict):
        v = raw.get(name)
        if isinstance(v, dict) and str(v.get("type", "")).lower() in ("list", "array"):
            return []
        if isinstance(v, str) and v.lower() in ("list", "array"):
            return []
    name_l = str(name).lower()
    if name_l in LIST_HINT:
        return []
    if name_l.endswith(LIST_SUFFIX):
        return []
    return None


def is_material(f):
    return f["name"].lower() not in ("case.json", "task.md")


def choose_status(case_found, case_ok, material_files, total_files):
    # 空输入目录 -> insufficient_evidence；有文件但缺 case.json -> input_error。
    if total_files == 0:
        return "insufficient_evidence"
    if not case_found:
        return "input_error"
    if not case_ok:
        return "input_error"
    if not material_files:
        return "insufficient_evidence"
    return "partial"


def build_result(case_id, status, fields, raw, now, errors, degradations, material_count):
    result = {"case_id": case_id, "status": status}
    for f in fields:
        result[f] = default_for_field(f, raw)
    result["artifacts"] = {
        "result": "result.json",
        "manifest": "manifest.json",
        "plan": "plan.json",
    }
    result["sources"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = []
    result["runtime"] = {
        "started_at": now,
        "script": "bootstrap.py",
        "python": platform.python_version(),
        "material_files": material_count,
    }
    result["change_log"] = [{
        "at": now,
        "stage": "bootstrap",
        "action": "write_skeleton",
        "detail": "case_id=%s status=%s fields=%s" % (case_id, status, ",".join(fields)),
    }]
    return result


def build_plan(case_id, now, files, skipped, fields, material_files, errors):
    figures = [f for f in material_files if f["kind"] == "image"]
    tables = [f for f in material_files if f["kind"] in ("table", "office")]
    texts = [f for f in material_files if f["kind"] == "text"]
    pdfs = [f for f in material_files if f["kind"] == "pdf"]
    required = {
        "figures": [f["relpath"] for f in figures],
        "tables": [f["relpath"] for f in tables],
    }
    field_plan = []
    for f in fields:
        field_plan.append({
            "field": f,
            "expected_kind": "unknown",
            "evidence_targets": [],
            "status": "pending",
            "result": None,
        })
    figure_plan = []
    for i, f in enumerate(figures, 1):
        figure_plan.append({
            "figure_id": "fig%d" % i,
            "path": f["relpath"],
            "kind": "image",
            "tasks": ["panel", "axes", "legend", "series", "datapoints",
                      "errorbars", "significance", "scalebar", "caption"],
            "status": "pending",
        })
    return {
        "schema": "sci-figure-plan/1.0",
        "case_id": case_id,
        "generated_at": now,
        "input_files": [f["relpath"] for f in files],
        "material": {
            "figures": [f["relpath"] for f in figures],
            "tables": [f["relpath"] for f in tables],
            "texts": [f["relpath"] for f in texts],
            "pdfs": [f["relpath"] for f in pdfs],
        },
        "required_objects": required,
        "mentioned_but_absent": [],
        "skipped": skipped,
        "output_contract_fields": fields,
        "field_plan": field_plan,
        "figure_plan": figure_plan,
        "errors": errors,
    }


def build_manifest(now, files, skipped):
    return {
        "schema": "sci-figure-manifest/1.0",
        "generated_at": now,
        "files": files,
        "skipped": skipped,
    }


def write_json(path, obj):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def run(args):
    now = now_iso(args.now)
    files, skipped = scan_input(args.input)
    case_obj, errors, degradations, case_found = load_case_json(files, args.input)
    case_ok = case_obj is not None
    material_files = [f for f in files if is_material(f)]
    fields, raw = extract_contract(case_obj)
    case_id = extract_case_id(case_obj)
    status = choose_status(case_found, case_ok, material_files, len(files))

    result = build_result(case_id, status, fields, raw, now, errors, degradations,
                          len(material_files))
    plan = build_plan(case_id, now, files, skipped, fields, material_files, errors)
    manifest = build_manifest(now, files, skipped)

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    write_json(os.path.join(args.output, "result.json"), result)
    write_json(os.path.join(args.work, "manifest.json"), manifest)
    write_json(os.path.join(args.work, "plan.json"), plan)

    # 中间表示也镜像一份到 output，便于复核
    write_json(os.path.join(args.output, "manifest.json"), manifest)
    write_json(os.path.join(args.output, "plan.json"), plan)
    return result, manifest, plan


def main(argv=None):
    _reconfigure_stdio()
    parser = argparse.ArgumentParser(description="科研图表 Skill：输入发现 + 结果骨架 + 中间表示")
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    parser.add_argument("--now", default=None, help="固定时间戳 ISO（用于复现/自检）")
    args = parser.parse_args(argv)

    try:
        result, _m, _p = run(args)
    except OSError as exc:
        # 写盘失败：尽力落最小合法产物，进程不崩
        minimal = {
            "case_id": "unknown",
            "status": "input_error",
            "artifacts": {},
            "sources": [],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "pending_human": [],
            "errors": [{"stage": "bootstrap", "kind": "write_failed", "detail": str(exc)}],
            "degradations": [],
            "limitations": ["write_failed"],
            "change_log": [{"at": now_iso(args.now), "stage": "bootstrap",
                            "action": "write_failed", "detail": str(exc)}],
        }
        try:
            os.makedirs(args.output, exist_ok=True)
            write_json(os.path.join(args.output, "result.json"), minimal)
        except OSError:
            print("FATAL: cannot write %s/result.json: %s" % (args.output, exc),
                  file=sys.stderr)
            return 1
        print(json.dumps(minimal, ensure_ascii=False), file=sys.stderr)
        return 1

    print("bootstrap ok: case_id=%s status=%s files=%d materials=%d fields=%s"
          % (result["case_id"], result["status"], len(_m["files"]),
             result["runtime"]["material_files"], ",".join(_p["output_contract_fields"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
