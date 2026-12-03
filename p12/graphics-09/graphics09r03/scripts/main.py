#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""curve-recovery Skill 入口（薄调度层，实现见 core.py）。

子命令：
  init      发现输入 + 契约解析 + 落盘 partial result.json 与 curve_model 骨架
  survey    材料清单与工具探测
  show      打印带 locator 的文本材料；图像给出 PNG 信息与取色提示
  probe     从 PNG 中按颜色提取曲线像素（校准/取点的机械支持）
  check     机械校验 /app/work/curve_model.json
  build     由 curve_model.json 确定性渲染 SVG/PNG/PDF/CSV + 最终 result.json
  selfcheck 复检产物 + re-render 字节一致性（确定性证明）

所有产物由 curve_model.json 唯一决定：不读时钟、不取随机数，同一输入两次运行
产物字节一致。运行时时间戳只进入 result.json 的 runtime/change_log，不进入内容哈希。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402

SKELETON_VERSION = "1.0.0"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class State:
    def __init__(self):
        self.errors = []
        self.degradations = []
        self.changes = []
        self.started = now_iso()


def write_json(path: Path, obj) -> bool:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(
            json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return True
    except OSError as exc:
        return False


def write_bytes(path: Path, data: bytes) -> bool:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)
        return True
    except OSError:
        return False


def resolve_dirs(args, state: State):
    input_root = Path(args.input).expanduser() if getattr(args, "input", None) else C.DEFAULT_INPUT
    work = Path(args.work).expanduser() if getattr(args, "work", None) else C.DEFAULT_WORK
    output = Path(args.output).expanduser() if getattr(args, "output", None) else C.DEFAULT_OUTPUT
    for d in (work, output):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            state.degradations.append(f"目录 {d} 创建失败: {exc.__class__.__name__}: {exc}")
    return input_root, work, output


def envelope(state: State, contract_keys: list, missing: list) -> dict:
    return {
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [
            {"time": now_iso(), "action": "run", "detail": "Skill 管线执行"}
        ],
        "errors": list(state.errors),
        "degradations": list(state.degradations),
        "runtime": {
            "skeleton_version": SKELETON_VERSION,
            "schema_version": C.SCHEMA_VERSION,
            "task_label": C.TASK_LABEL,
            "contract_keys": list(contract_keys),
            "contract_missing": list(missing),
            "started_at": state.started,
        },
    }


def finalize_result(output: Path, payload: dict, state: State, keys: list, missing: list) -> dict:
    result, miss = C.fill_contract(keys, payload)
    for k in C.ENVELOPE_KEYS:
        result.setdefault(k, envelope(state, keys, missing).get(k, [] if k != "runtime" else {}))
    result["content_sha256"] = C.content_hash(result)
    write_json(output / "result.json", result)
    return result


def cmd_init(args, state: State) -> int:
    input_root, work, output = resolve_dirs(args, state)
    case = C.load_case(input_root, state.errors)
    materials = C.discover_inputs(input_root, state.errors)
    keys = C.contract_keys(case, state.degradations)
    case_id = case.get("case_id") or "unknown"
    index = {
        "case_id": case_id, "input_root": str(input_root),
        "materials": materials, "contract_keys": keys,
    }
    write_json(work / "index.json", index)
    write_json(work / "curve_model.skeleton.json", C.model_skeleton(case_id))
    payload = {"case_id": case_id, "status": "partial"}
    result = finalize_result(output, payload, state, keys, [k for k in keys if k not in payload])
    if not materials or case_id == "unknown":
        result.setdefault("uncertainty", []).append({
            "item": "case.json", "reason": "未找到 case.json 或缺少 case_id",
            "impact": "无法确定案例身份", "mitigation": "补足 /input/case.json 后重跑 init",
        })
        write_json(output / "result.json", result)
    print(json.dumps({
        "stage": "init", "case_id": case_id, "materials": len(materials),
        "contract_keys": keys, "output": str(output),
        "next": "survey → show/probe 读材料 → 写 work/curve_model.json → check → build",
    }, ensure_ascii=False))
    return 0


def cmd_survey(args, state: State) -> int:
    input_root, work, _out = resolve_dirs(args, state)
    index, err = C.read_json(work / "index.json")
    if err or not isinstance(index, dict):
        case = C.load_case(input_root, state.errors)
        index = {"materials": C.discover_inputs(input_root, state.errors), "case_id": case.get("case_id")}
    tools = {
        "python": sys.version.split()[0],
        "numpy": _importable("numpy"),
        "matplotlib": _importable("matplotlib"),
        "pillow": _importable("PIL"),
        "pdftoppm": _which("pdftoppm"),
        "rsvg_convert": _which("rsvg-convert"),
    }
    report = {"materials": index.get("materials", []), "tools": tools, "time": now_iso()}
    write_json(work / "survey.json", report)
    print(json.dumps(report, ensure_ascii=False))
    return 0


def _importable(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _which(name: str) -> bool:
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if d and (Path(d) / name).is_file():
            return True
    return False


def cmd_show(args, state: State) -> int:
    input_root, work, _out = resolve_dirs(args, state)
    index, err = C.read_json(work / "index.json")
    if err or not isinstance(index, dict):
        case = C.load_case(input_root, state.errors)
        index = {"materials": C.discover_inputs(input_root, state.errors)}
    materials = index.get("materials", [])
    if args.source:
        materials = [m for m in materials if m.get("source_id") == args.source]
    budget = max(0, int(args.max_chars))
    printed = 0
    for m in materials:
        if budget <= 0:
            print("\n[截断] 达到字符预算，其余材料用 --source 单独查看")
            break
        path = input_root / m["rel_path"]
        print(f"\n===== [{m['source_id']}] {m['rel_path']} ({m['kind']}, {m['size_bytes']}B) =====")
        if m["kind"] in ("text", "task", "contract", "csv"):
            text, terr = C.read_text(path)
            if terr:
                state.degradations.append(terr)
                print(f"[降级] {terr}")
                continue
            for i, line in enumerate(text.splitlines(), 1):
                chunk = line[:budget]
                budget -= len(chunk)
                print(f"[{m['source_id']}|line.{i}] {chunk}")
                printed += 1
                if budget <= 0:
                    break
        elif m["kind"] == "image":
            info, ierr = C.png_info(path)
            if ierr:
                print(f"[图像信息] {ierr}（JPEG 等非 PNG 请用平台工具取色）")
            else:
                print(f"[图像信息] {info['width']}x{info['height']} bit={info['bit_depth']} "
                      f"color={info['color_type']} interlace={info['interlace']}")
                print("[提示] 用 probe 提取系列色像素：python scripts/main.py probe "
                      "--image plot.png --color '#RRGGBB' --tolerance 30")
        else:
            print(f"[二进制材料] 类型 {m['kind']}，脚本不解码，用平台工具查看")
    print(f"\n已打印 {printed} 个文本段落。引用时连同 source_id 与 locator 一起记录。")
    return 0


def cmd_probe(args, state: State) -> int:
    input_root, _work, _out = resolve_dirs(args, state)
    path = Path(args.image)
    if not path.is_absolute():
        path = input_root / path
    target = C.color_hex_to_rgb(args.color)
    hits, note = C.probe_color(path, target, int(args.tolerance), state.errors, int(args.limit))
    if note == "error" or hits is None:
        print(json.dumps({"ok": False, "error": state.errors[-1] if state.errors else "unknown"},
                         ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "image": str(path), "color": args.color,
                      "tolerance": int(args.tolerance), "hits": len(hits),
                      "truncated": note == "truncated",
                      "sample": hits[:200]}, ensure_ascii=False))
    return 0


def cmd_check(args, state: State) -> int:
    input_root, work, _out = resolve_dirs(args, state)
    model, err = C.read_json(work / "curve_model.json")
    report = {"checked_at": now_iso(), "model": str(work / "curve_model.json"),
              "items": [], "fail": 0, "warn": 0}
    if err:
        report["items"].append({"level": "FAIL", "id": "curve_model.json", "detail": err})
        report["fail"] = 1
    else:
        fails, warns, items = C.validate_model(model, [])
        report.update({"items": items, "fail": fails, "warn": warns})
    write_json(work / "check_report.json", report)
    for item in report["items"]:
        print(f"[{item['level']}] {item['id']}: {item['detail']}")
    print(json.dumps({"stage": "check", "fail": report["fail"], "warn": report["warn"],
                      "report": str(work / "check_report.json"),
                      "hint": "FAIL=0 后再 build"}, ensure_ascii=False))
    return 0


def cmd_build(args, state: State) -> int:
    input_root, work, output = resolve_dirs(args, state)
    case = C.load_case(input_root, state.errors)
    case_id = case.get("case_id") or "unknown"
    keys = C.contract_keys(case, state.degradations)
    index, _ = C.read_json(work / "index.json")
    if not isinstance(index, dict):
        index = {"materials": C.discover_inputs(input_root, state.errors)}
    sources = index.get("materials", [])

    model, merr = C.read_json(work / "curve_model.json")
    if merr:
        state.errors.append(f"curve_model.json 不可用: {merr}")
        model = C.model_skeleton(case_id)

    fails, warns, _items = C.validate_model(model, sources)
    sorted_model = C.sort_model(model)
    artifacts = C.render_all(sorted_model)
    notes = artifacts["notes"]

    write_bytes(output / C.SVG_NAME, artifacts["svg"])
    write_bytes(output / C.PNG_NAME, artifacts["png"])
    write_bytes(output / C.PDF_NAME, artifacts["pdf"])
    write_bytes(output / C.CSV_NAME, artifacts["csv"])
    write_json(output / C.MODEL_NAME, sorted_model)

    svg_text = artifacts["svg"].decode("utf-8")
    content_map = C.build_content_map(sorted_model)
    provenance = C.build_provenance(sorted_model)
    evidence_map = C.build_evidence_map(sorted_model)
    exceptions = [{"item": n, "reason": "纯标准库渲染限制", "impact": "见 SVG 完整内容"}
                  for n in notes]

    checks = C.compliance_checks(sorted_model, output, svg_text, artifacts["svg_meta"],
                                 content_map)

    # status 判定：诚实反映材料与校验结果
    series_count = len(sorted_model.get("series", []))
    if not case.get("case_id") or state.errors:
        status = "input_error"
    elif series_count == 0:
        status = "insufficient_evidence"
    elif fails == 0 and all(c["verdict"] == "pass" for c in checks):
        status = "complete"
    else:
        status = "partial"
    if merr:
        status = "partial"

    recovered = {
        "source_image": sorted_model.get("source_image"),
        "axes": sorted_model.get("axes"),
        "series": [
            {"id": str(s.get("id")), "label": s.get("label"), "color": s.get("color"),
             "points": s.get("points")}
            for s in sorted_model.get("series", [])
        ],
    }
    editable_source = {
        "path": C.SVG_NAME, "format": "svg", "editable": True,
        "layers": artifacts["svg_meta"].get("layers", []),
        "text_count": artifacts["svg_meta"].get("text_count", 0),
        "sha256": C.sha256_bytes(artifacts["svg"]),
    }
    export_artifact = {
        "png": {"path": C.PNG_NAME, "width": C.png_dimensions(output / C.PNG_NAME)[0],
                "height": C.png_dimensions(output / C.PNG_NAME)[1], "dpi": 96,
                "engine": "stdlib-zlib-raster"},
        "pdf": {"path": C.PDF_NAME, "pages": C.pdf_page_count(output / C.PDF_NAME),
                "vector": True, "engine": "stdlib-text-fallback"},
        "csv": {"path": C.CSV_NAME, "format": "csv", "engine": "stdlib-csv"},
    }

    payload = {
        "case_id": case_id, "status": status,
        "editable_source": editable_source,
        "editable_source_files": [{
            "path": C.SVG_NAME, "kind": "svg", "layers": True, "editable_text": True,
            "sha256": editable_source["sha256"],
        }],
        "export_artifact": export_artifact,
        "export_files": [
            {"path": C.PNG_NAME, "format": "png", "width_px": export_artifact["png"]["width"],
             "height_px": export_artifact["png"]["height"], "dpi": 96,
             "color_space": "RGB", "font_check": "rasterized", "tool": "stdlib-zlib"},
            {"path": C.PDF_NAME, "format": "pdf", "pages": export_artifact["pdf"]["pages"],
             "vector": True, "font_check": "ascii-only", "tool": "stdlib"},
            {"path": C.CSV_NAME, "format": "csv", "tool": "stdlib-csv"},
        ],
        "recovered_data": recovered,
        "content_map": content_map,
        "provenance": provenance,
        "evidence_map": evidence_map,
        "compliance_checks": checks,
        "exceptions": exceptions,
        "sources": sources,
        "uncertainty": [],
        "pending_human": [],
        "errors": list(state.errors),
        "degradations": list(state.degradations),
    }
    if not sources:
        payload["uncertainty"].append({
            "item": "材料", "reason": "未发现输入材料文件",
            "impact": "曲线来源与像素溯源为空", "mitigation": "补足 /input 材料后重跑",
        })
    if fails:
        payload["uncertainty"].append({
            "item": "curve_model 校验", "reason": f"{fails} 项 FAIL",
            "impact": "部分曲线/校准不可靠，状态降为 partial",
            "mitigation": "按 check 报告修正曲线模型",
        })

    result, missing = C.fill_contract(keys, payload)
    for k in C.ENVELOPE_KEYS:
        result.setdefault(k, envelope(state, keys, missing).get(k, [] if k != "runtime" else {}))
    result["content_sha256"] = C.content_hash(result)
    write_json(output / "result.json", result)
    write_bytes(output / C.REPORT_NAME,
                C.render_report(sorted_model, checks, exceptions).encode("utf-8"))

    print(json.dumps({
        "stage": "build", "status": status, "contract_keys": keys,
        "contract_missing": missing, "output": str(output),
        "files": sorted(p.name for p in output.iterdir() if p.is_file()),
    }, ensure_ascii=False))
    return 0


def cmd_selfcheck(args, state: State) -> int:
    input_root, work, output = resolve_dirs(args, state)
    case = C.load_case(input_root, state.errors)
    keys = C.contract_keys(case, state.degradations)
    result, err = C.read_json(output / "result.json")
    items = []

    def add(level, cid, detail):
        items.append({"level": level, "id": cid, "detail": detail})

    if err:
        add("FAIL", "result.json", err)
    elif not isinstance(result, dict):
        add("FAIL", "result.json", "不是 JSON 对象")
    else:
        missing = [k for k in keys if k not in result]
        add("PASS" if not missing else "FAIL", "contract.keys",
            "契约键齐全" if not missing else f"缺键: {missing}")
        add("PASS" if result.get("status") in C.ALLOWED_STATUS else "FAIL",
            "status", f"status={result.get('status')!r}")
        editable = result.get("editable_source") or {}
        svg_path = output / str(editable.get("path", C.SVG_NAME))
        if svg_path.is_file() and svg_path.stat().st_size > 0:
            add("PASS", "editable_source", f"{editable.get('path', C.SVG_NAME)} 存在且非空")
        else:
            add("FAIL", "editable_source", "可编辑源文件缺失或为空")
        png_path = output / C.PNG_NAME
        pdf_path = output / C.PDF_NAME
        add("PASS" if C.png_dimensions(png_path)[0] > 0 else "FAIL", "export.png",
            f"PNG {C.png_dimensions(png_path)}")
        add("PASS" if C.pdf_page_count(pdf_path) >= 1 else "FAIL", "export.pdf",
            f"PDF 页数 {C.pdf_page_count(pdf_path)}")

    # 确定性：从同一 curve_model 重新渲染，与已交付产物逐字节比较
    model, merr = C.read_json(work / "curve_model.json")
    if merr:
        add("FAIL", "determinism", f"无法读回 curve_model.json: {merr}")
    else:
        re_artifacts = C.render_all(C.sort_model(model))
        pairs = [(C.SVG_NAME, re_artifacts["svg"]), (C.PNG_NAME, re_artifacts["png"]),
                 (C.PDF_NAME, re_artifacts["pdf"]), (C.CSV_NAME, re_artifacts["csv"])]
        ident = True
        for name, fresh in pairs:
            path = output / name
            if path.is_file():
                if C.sha256_bytes(fresh) != C.sha256_bytes(path.read_bytes()):
                    ident = False
                    add("FAIL", "determinism", f"{name} 两次渲染字节不一致")
        add("PASS" if ident else "FAIL", "determinism",
            "同输入两次渲染字节一致" if ident else "产物存在非确定差异")

    report = {"checked_at": now_iso(), "items": items,
              "pass": sum(1 for i in items if i["level"] == "PASS"),
              "warn": sum(1 for i in items if i["level"] == "WARN"),
              "fail": sum(1 for i in items if i["level"] == "FAIL")}
    write_json(work / "selfcheck.json", report)
    try:
        write_json(output / "selfcheck.json", report)
    except OSError:
        pass
    for item in items:
        print(f"[{item['level']}] {item['id']}: {item['detail']}")
    print(json.dumps({"stage": "selfcheck", "pass": report["pass"],
                      "warn": report["warn"], "fail": report["fail"]}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description=C.TASK_LABEL + "：先读图校准取点，再确定性渲染可编辑源与导出件。",
    )
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--input", default=None, help="输入目录（默认 /input）")
        p.add_argument("--work", default=None, help="工作目录（默认 /app/work）")
        p.add_argument("--output", default=None, help="产物目录（默认 /app/output）")

    p = sub.add_parser("init", help="建索引 + partial result.json + 模型骨架")
    common(p)
    p = sub.add_parser("survey", help="材料清单与工具探测")
    common(p)
    p = sub.add_parser("show", help="打印带 locator 的文本材料")
    common(p)
    p.add_argument("--source", default=None, help="只看某 source_id")
    p.add_argument("--max-chars", type=int, default=16000, help="字符预算")
    p = sub.add_parser("probe", help="按颜色提取 PNG 曲线像素")
    common(p)
    p.add_argument("--image", required=True, help="PNG 路径（相对 input 或绝对）")
    p.add_argument("--color", required=True, help="目标色，如 #1f77b4 或 31,119,180")
    p.add_argument("--tolerance", type=int, default=30, help="RGB 欧氏距离容差")
    p.add_argument("--limit", type=int, default=8000, help="最多返回像素数")
    p = sub.add_parser("check", help="校验 curve_model.json")
    common(p)
    p = sub.add_parser("build", help="渲染 SVG/PNG/PDF/CSV + result.json")
    common(p)
    p = sub.add_parser("selfcheck", help="复检产物 + 确定性 re-render 比对")
    common(p)
    return ap


def emergency(args, state: State, tb: str):
    input_root, work, output = C.DEFAULT_INPUT, C.DEFAULT_WORK, C.DEFAULT_OUTPUT
    try:
        input_root, work, output = resolve_dirs(args, state)
    except Exception:
        pass
    case = C.load_case(input_root, state.errors)
    keys = C.contract_keys(case, state.degradations)
    payload = {"case_id": case.get("case_id") or "unknown", "status": "input_error",
               "errors": list(state.errors) + [tb.strip().splitlines()[-1] if tb.strip() else "unknown"]}
    result, missing = C.fill_contract(keys, payload)
    for k in C.ENVELOPE_KEYS:
        result.setdefault(k, envelope(state, keys, missing).get(k, [] if k != "runtime" else {}))
    result.setdefault("uncertainty", []).append({
        "item": "未捕获异常", "reason": "脚本执行中断",
        "impact": "未生成完整产物", "mitigation": "查看 errors 定位后重跑",
    })
    write_json(output / "result.json", result)
    print(json.dumps({"stage": "emergency", "status": "input_error",
                      "error": tb.strip().splitlines()[-1] if tb.strip() else "unknown"},
                     ensure_ascii=False))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    state = State()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 0
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    handlers = {
        "init": cmd_init, "survey": cmd_survey, "show": cmd_show, "probe": cmd_probe,
        "check": cmd_check, "build": cmd_build, "selfcheck": cmd_selfcheck,
    }
    try:
        return handlers[args.cmd](args, state)
    except BaseException:
        emergency(args, state, traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
