#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — fact-ledger-writing Skill 的共享数据模型与确定性工具。

设计取舍（区别于“先写稿、后补标记”的常见做法）：
  本包把「材料索引 / 事实台账 / 文献台账 / 成稿计划」作为唯一事实来源。
  稿件由计划组装，任何 [S:id]/[C:key] 都必须先在台账中登记，否则校验失败。
  本模块只做确定性读写与契约处理，不生成任何科研内容。

仅依赖 Python 标准库；所有路径由命令行传入，脚本内使用相对定位（本文件目录）。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone

# 中间表示 schema 版本（写入结果 version_limits，便于他人复核）
SCHEMA = {
    "material_index": "material-index/1",
    "ledger": "fact-ledger/1",
    "bibliography": "bibliography/1",
    "plan": "draft-plan/1",
}

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单材料文件上限，超限跳过并记录，不读入内存

DEFAULT_CONTRACT = ["deliverable", "fact_source_map", "version_limits"]

TAG_S = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
TAG_C = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")
FLAG_MARKERS = ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]")

# result.json 附加字段默认值：列表型 / 对象型 / 其余为 null
LIST_FIELDS = ("fact_source_map", "sources", "change_log", "uncertainty",
               "pending_human", "errors", "degradations")
DICT_FIELDS = ("version_limits", "runtime")

DEFAULT_PLAN = {
    "schema": "draft-plan/1",
    "title": "",
    "template": "",
    "sections": [],
    "declarations": [],
    "figure_ids": [],
    "table_ids": [],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_ws(s) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


# ---------------- 文件 IO（容错：BOM / 坏编码 / 坏 JSON 均不抛异常） ----------------

def read_text(path):
    if not os.path.isfile(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            return None
    return None


def read_json(path, default=None):
    txt = read_text(path)
    if txt is None:
        return default, ["cannot read file: %s" % path]
    try:
        return json.loads(txt), []
    except json.JSONDecodeError as exc:
        return default, ["bad JSON %s: %s" % (path, exc)]


def write_text(path, text):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".part-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


# ---------------- 输入发现（先扫描，不假设固定文件名/键名） ----------------

def scan_input(input_dir):
    root = os.path.abspath(input_dir)
    if not os.path.isdir(root):
        return [], [], ["input directory missing: %s" % root]
    files, skipped = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace("\\", "/")
            if name.startswith(".") or rel.startswith("."):
                continue
            ext = os.path.splitext(name)[1].lower()
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            rec = {"relpath": rel, "abs": full, "name": name, "ext": ext,
                   "size": size, "status": "discovered", "parsed": None, "note": ""}
            if size > MAX_FILE_BYTES:
                rec["status"] = "skipped"
                rec["note"] = "size %d > %d bytes" % (size, MAX_FILE_BYTES)
                skipped.append(rec)
                continue
            files.append(rec)
    files.sort(key=lambda r: r["relpath"])
    return files, skipped, []


def find_case(input_dir):
    root = os.path.abspath(input_dir)
    for name in ("case.json", "input.json"):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            return p
    if os.path.isdir(root):
        for name in sorted(os.listdir(root)):
            if name.lower().endswith(".json"):
                p = os.path.join(root, name)
                obj, _ = read_json(p, None)
                if isinstance(obj, dict) and ("output_contract" in obj or "id" in obj or "case_id" in obj):
                    return p
    return None


def load_case(input_dir):
    path = find_case(input_dir)
    if path is None:
        return None, None, ["no case.json / input.json found in %s" % input_dir]
    obj, errs = read_json(path, None)
    return obj, path, errs


def case_id(case_obj, path=None):
    if isinstance(case_obj, dict):
        for key in ("id", "case_id", "caseId"):
            v = case_obj.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if path:
        return os.path.splitext(os.path.basename(path))[0]
    return "unknown"


def contract_fields(case_obj):
    if not isinstance(case_obj, dict):
        return list(DEFAULT_CONTRACT)
    c = case_obj.get("output_contract")
    if isinstance(c, (list, dict)):
        out = [k for k in c if isinstance(k, str) and k.strip()]
        return out or list(DEFAULT_CONTRACT)
    if isinstance(c, str) and c.strip():
        return [c.strip()]
    return list(DEFAULT_CONTRACT)


def field_default(field):
    if field in LIST_FIELDS:
        return []
    if field in DICT_FIELDS:
        return {}
    return None


def result_skeleton(case_obj, case_path):
    result = {"case_id": case_id(case_obj, case_path)}
    for f in contract_fields(case_obj):
        result[f] = field_default(f)
    result.update({
        "status": "partial",
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": now_iso(), "finished_at": None, "seconds": None},
    })
    return result


def log_change(result, step, note):
    result.setdefault("change_log", [])
    result["change_log"].append({"ts": now_iso(), "step": step, "note": note})


def empty_ledger():
    return {"schema": SCHEMA["ledger"], "claims": [], "conflicts": [], "gaps": []}


def empty_bibliography():
    return {"schema": SCHEMA["bibliography"], "entries": []}


def empty_plan():
    return dict(DEFAULT_PLAN)
