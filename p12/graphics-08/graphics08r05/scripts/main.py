#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""errorbar-sample-counter 入口：生物实验样本计数与误差线 Skill 的薄调度层。

命令序列（详见 SKILL.md）：
  python scripts/main.py init       建索引 + partial result.json + 工作稿模板
  python scripts/main.py show       打印带 locator 的材料原文（供逐字取证）
  python scripts/main.py check      机械校验工作稿（分组/误差/n/引文命中）
  python scripts/main.py build      渲染 SVG/PNG/PDF + 最终 result.json（无条件收口）
  python scripts/main.py selfcheck  只复检产物，不重做

设计原则：任何一步中断或异常都保证 /app/output/result.json 是契约键齐全、可解析
的交付；退出码恒为 0。实现集中在 core.py（纯标准库）。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

from core import (
    PROFILE, PROFILE_ROOTS, TASK_LABEL, SKILL_VERSION, _collect_svg_ids,
    _pdf_page_count, _png_size, build_corpus, build_full_result, build_index,
    contract_keys, draft_skeleton, fail_hard, make_partial_result,
    material_paragraphs, read_json, record_change, resolve_dirs, step,
    validate_draft, write_json, write_result,
)

PKG_ROOT = Path(__file__).resolve().parent.parent

# 本地自检器按此常量推断档位；与 core.PROFILE 保持一致
PROFILE = "artifact"

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def load_case(input_root: Path):
    case, err = read_json(input_root / "case.json")
    if err:
        fail_hard(err)
        return {}, err
    return case if isinstance(case, dict) else {}, None


def cmd_init(args) -> None:
    step("init")
    record_change("init", "scaffold", "建立输入索引并落盘 partial 结果骨架")
    input_root, work, output = resolve_dirs(args)
    case, case_err = load_case(input_root)
    index = build_index(input_root, case)
    keys = contract_keys(case)
    write_json(work / "index.json", index)
    write_json(work / "draft.skeleton.json", draft_skeleton())
    partial = make_partial_result(
        case, bool(case_err), index, keys,
        "init 仅完成索引与契约占位；图形内容需 Agent 阅读材料后写入 draft.json 再 build",
    )
    write_result(output, partial)
    print(json.dumps({
        "stage": "init", "case_id": partial.get("case_id"),
        "materials": len(index["materials"]), "contract_keys": keys,
        "output": str(output), "skill_version": SKILL_VERSION,
        "next": "先 show 读材料，再把 work/draft.json 写好，check 通过后 build",
    }, ensure_ascii=False))


def cmd_show(args) -> None:
    step("show")
    input_root, work, _output = resolve_dirs(args)
    index, err = read_json(work / "index.json")
    if err or not isinstance(index, dict):
        case, _ = load_case(input_root)
        index = build_index(input_root, case)
        record_change("show", "reindex", "index.json 缺失，show 阶段临时重建")
    materials = index.get("materials", [])
    if args.source:
        materials = [m for m in materials if m.get("source_id") == args.source]
    budget = max(0, int(args.max_chars))
    printed = 0
    for mat in materials:
        if budget <= 0:
            print(f"\n[截断] 达到 --max-chars={args.max_chars}，其余材料请用 --source 单独查看")
            break
        print(f"\n===== [{mat['source_id']}] {mat['rel_path']} ({mat['kind']}, {mat['size_bytes']}B) =====")
        paragraphs, why = material_paragraphs(input_root / mat["rel_path"])
        if why:
            print(f"[降级] {why}")
            continue
        for locator, text in paragraphs:
            if budget <= 0:
                print("[截断] 材料过长，剩余段落未打印")
                break
            chunk = text[:budget]
            budget -= len(chunk)
            printed += 1
            print(f"[{mat['source_id']}|{locator}] {chunk}")
    print(f"\n已打印 {printed} 个段落；引用时请连同 source_id 与 locator 一起记录，quote 逐字复制。")


def cmd_check(args) -> None:
    step("check")
    input_root, work, _output = resolve_dirs(args)
    case, _err = load_case(input_root)
    index = build_index(input_root, case)
    corpus = build_corpus(input_root, index)
    draft, err = read_json(work / "draft.json")
    report = {"checked_at": None, "draft": str(work / "draft.json"),
              "profile": PROFILE, "items": [], "fail": 0, "warn": 0}
    if err:
        report["items"].append({"id": "draft.json", "level": "FAIL", "detail": err})
        report["fail"] = 1
    else:
        fail_count, warn_count, items = validate_draft(draft, corpus)
        report.update({"items": items, "fail": fail_count, "warn": warn_count})
    write_json(work / "check_report.json", report)
    for item in report["items"]:
        print(f"[{item['level']}] {item['id']}: {item['detail']}")
    print(json.dumps({
        "stage": "check", "fail": report["fail"], "warn": report["warn"],
        "report": str(work / "check_report.json"),
        "hint": "FAIL 为 0 后再 build；WARN 建议逐条确认",
    }, ensure_ascii=False))


def cmd_build(args) -> None:
    step("build")
    record_change("build", "finalize", "渲染 SVG/PNG/PDF 并回填输出契约")
    input_root, work, output = resolve_dirs(args)
    case, case_err = load_case(input_root)
    index = build_index(input_root, case)
    keys = contract_keys(case)
    draft, draft_err = read_json(work / "draft.json")
    result = build_full_result(case, bool(case_err), index, keys, draft, draft_err, output)
    write_result(output, result)
    files = sorted(p.name for p in output.iterdir() if p.is_file()) if output.is_dir() else []
    print(json.dumps({
        "stage": "build", "status": result.get("status"),
        "contract_keys": keys, "output": str(output), "files": files,
    }, ensure_ascii=False))


def cmd_selfcheck(args) -> None:
    step("selfcheck")
    input_root, work, output = resolve_dirs(args)
    case, _err = load_case(input_root)
    keys = contract_keys(case)
    result, err = read_json(output / "result.json")
    items = []

    def add(level, check_id, detail):
        items.append({"level": level, "id": check_id, "detail": detail})

    if err:
        add("FAIL", "result.json", err)
    elif not isinstance(result, dict):
        add("FAIL", "result.json", "不是 JSON 对象")
    else:
        missing = [k for k in keys if k not in result]
        add("PASS" if not missing else "FAIL", "contract.keys",
            "契约键齐全" if not missing else f"缺键: {missing}")
        add("PASS" if result.get("case_id") == case.get("case_id") else "WARN", "case_id",
            "case_id 与输入一致")
        editable = result.get("editable_source") or {}
        svg_path = output / str(editable.get("path", "")) if isinstance(editable, dict) else None
        add("PASS" if svg_path and svg_path.is_file() and svg_path.stat().st_size > 0 else "FAIL",
            "editable_source", f"{editable.get('path')} 存在且非空" if svg_path else "缺失")
        export = result.get("export_artifact") or {}
        if isinstance(export, dict):
            png = export.get("png") or {}
            pdf = export.get("pdf") or {}
            add("PASS" if _png_size(output / str(png.get("path", "")))[0] > 0 else "FAIL",
                "export.png", f"PNG 尺寸 {_png_size(output / str(png.get('path', '')))}")
            add("PASS" if _pdf_page_count(output / str(pdf.get("path", ""))) >= 1 else "FAIL",
                "export.pdf", f"PDF 页数 {_pdf_page_count(output / str(pdf.get('path', '')))}")
        content_map = result.get("content_map") or []
        if svg_path and svg_path.is_file() and isinstance(content_map, list):
            svg_ids = set(_collect_svg_ids(svg_path.read_text(encoding="utf-8", errors="replace")))
            map_ids = {item.get("id") for item in content_map if isinstance(item, dict) and item.get("id")}
            miss = sorted(map_ids - svg_ids)
            add("PASS" if not miss else "FAIL", "content_map.ids",
                "元素 id 均对应 SVG" if not miss else f"SVG 中缺: {miss[:3]}")
    report = {"items": items, "pass": sum(1 for i in items if i["level"] == "PASS"),
              "warn": sum(1 for i in items if i["level"] == "WARN"),
              "fail": sum(1 for i in items if i["level"] == "FAIL")}
    write_json(work / "selfcheck.json", report)
    for item in items:
        print(f"[{item['level']}] {item['id']}: {item['detail']}")
    print(json.dumps({"stage": "selfcheck", "pass": report["pass"],
                      "warn": report["warn"], "fail": report["fail"]}, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description=f"{TASK_LABEL}：从材料抽取分组均值/误差/n，生成带误差线与样本计数的可编辑 SVG 与 PNG/PDF。",
    )
    sub = parser.add_subparsers(dest="cmd", metavar="{init,show,check,build,selfcheck}")

    def common(p):
        p.add_argument("--input", default=None, help="输入目录（默认 /input）")
        p.add_argument("--work", default=None, help="工作目录（默认 /app/work）")
        p.add_argument("--output", default=None, help="产物目录（默认 /app/output，不可写自动兜底）")

    p_init = sub.add_parser("init", help="建索引并写 partial result.json")
    common(p_init)
    p_show = sub.add_parser("show", help="打印带 locator 的材料原文")
    common(p_show)
    p_show.add_argument("--source", default=None, help="只看某个 source_id，如 S2")
    p_show.add_argument("--max-chars", type=int, default=12000, help="打印字符预算")
    p_check = sub.add_parser("check", help="机械校验工作稿")
    common(p_check)
    p_build = sub.add_parser("build", help="生成 SVG/PNG/PDF 与 final result.json")
    common(p_build)
    p_self = sub.add_parser("selfcheck", help="只复检产物，不重做")
    common(p_self)
    return parser


def emergency_finalize(args, tb: str) -> None:
    try:
        input_root, work, output = resolve_dirs(args)
    except Exception:
        input_root, work, output = Path("/input"), Path.cwd() / "skill_work", Path.cwd()
    try:
        case, case_err = load_case(input_root)
    except Exception:
        case, case_err = {}, True
    try:
        keys = contract_keys(case)
    except Exception:
        keys = list(PROFILE_ROOTS)
    index = build_index(input_root, case)
    result = make_partial_result(case, True, index, keys, "未捕获异常，走应急收口")
    result["status"] = "input_error"
    result["errors"] = result.get("errors", []) + [f"未捕获异常: {tb.strip().splitlines()[-1] if tb.strip() else 'unknown'}"]
    result["pending_human"] = ["查看 errors 字段中的异常栈定位问题"]
    result["runtime"] = result.get("runtime", {})
    result["runtime"]["emergency"] = True
    write_result(output, result)
    print(json.dumps({"stage": "emergency", "status": "input_error",
                      "error": tb.strip().splitlines()[-1] if tb.strip() else "unknown"},
                     ensure_ascii=False))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 0
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    handlers = {"init": cmd_init, "show": cmd_show, "check": cmd_check,
                "build": cmd_build, "selfcheck": cmd_selfcheck}
    try:
        handlers[args.cmd](args)
    except BaseException:
        emergency_finalize(args, traceback.format_exc())
    return 0


if __name__ == "__main__":
    sys.exit(main())
