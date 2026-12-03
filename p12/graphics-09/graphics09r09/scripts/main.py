#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 曲线图片数据恢复与可编辑重绘 Skill 入口（仅 Python 标准库）。

子命令：
  scaffold   读 /input 下的 case.json + task.md，先落盘合法 partial result.json
  discover   扫描材料、读取图像尺寸与可解码性，写 /app/work/material_index.json
  merge      把 deliverables.json（产物路径 / 溯源 / 误差）合并进 result.json
  validate   校验 result.json 契约与产物可打开性
  pngdecode  用标准库解码 8-bit PNG 并输出形状统计（验证无第三方库退化路径）

设计要点：输入先发现、契约先回填、错误先落盘；任何异常都不留下残缺 result.json。
"""
import argparse
import csv
import json
import os
import struct
import sys
import time
import zlib
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))

ALLOWED_STATUS = {"complete", "partial", "failed", "insufficient_evidence", "input_error", "ok"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
DATA_EXTS = {".csv", ".tsv", ".txt", ".json", ".xlsx", ".xls"}
STD_FIELDS = [
    "primary_outputs", "editable_source_files", "export_files", "data_files",
    "provenance", "evidence_map", "sources", "uncertainty", "pending_human",
    "errors", "degradations",
]

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# ---------------------------------------------------------------- IO 容错
def read_text(path, cap=2 * 1024 * 1024):
    """utf-8-sig 优先，坏编码降级 latin-1；超限返回前 cap 字节并标记。"""
    if not os.path.exists(path):
        return "", "missing"
    size = os.path.getsize(path)
    if size > cap:
        note = "truncated:%d>%d" % (size, cap)
    else:
        note = ""
    with open(path, "rb") as f:
        raw = f.read(cap)
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), note
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), note


def load_json(path):
    text, note = read_text(path)
    if not text.strip():
        return None, "empty:" + note if note else "empty"
    try:
        return json.loads(text), note
    except Exception as e:  # noqa: BLE001
        return None, "bad_json:%s" % e


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------- 图像信息（标准库）
def _png_chunks(data):
    i = 8
    while i + 8 <= len(data):
        length = struct.unpack(">I", data[i:i + 4])[0]
        yield data[i + 4:i + 8], data[i + 8:i + 8 + length]
        i += 12 + length


def png_info(data):
    if not data.startswith(PNG_SIG):
        raise ValueError("not png")
    for ctype, payload in _png_chunks(data):
        if ctype == b"IHDR":
            if len(payload) < 13:
                raise ValueError("bad IHDR")
            w, h = struct.unpack(">II", payload[:8])
            return {"format": "png", "width": w, "height": h,
                    "bit_depth": payload[8], "color_type": payload[9],
                    "interlace": payload[12]}
    raise ValueError("no IHDR")


def jpeg_info(data):
    if data[:2] != b"\xff\xd8":
        raise ValueError("not jpeg")
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA or i + 2 > n:
            break
        seg = struct.unpack(">H", data[i:i + 2])[0]
        i += 2
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if i + 7 <= n:
                h = struct.unpack(">H", data[i + 3:i + 5])[0]
                w = struct.unpack(">H", data[i + 5:i + 7])[0]
                return {"format": "jpeg", "width": w, "height": h}
        i += max(0, seg - 2)
    raise ValueError("no SOF")


def bmp_info(data):
    if data[:2] != b"BM":
        raise ValueError("not bmp")
    if len(data) < 26:
        raise ValueError("bmp too short")
    hsize = struct.unpack("<I", data[14:18])[0]
    if hsize >= 40:
        w = struct.unpack("<i", data[18:22])[0]
        h = struct.unpack("<i", data[22:26])[0]
    elif hsize == 12:
        w = struct.unpack("<H", data[18:20])[0]
        h = struct.unpack("<H", data[20:22])[0]
    else:
        raise ValueError("unsupported DIB %d" % hsize)
    return {"format": "bmp", "width": w, "height": abs(h)}


def gif_info(data):
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("not gif")
    w, h = struct.unpack("<HH", data[6:10])
    return {"format": "gif", "width": w, "height": h}


def image_info(path, cap=6 * 1024 * 1024):
    """按魔数而非扩展名识别；返回 {format,width,height,...} 或 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(min(os.path.getsize(path), cap))
    except OSError as e:
        return None
    for fn in (png_info, jpeg_info, bmp_info, gif_info):
        try:
            return fn(head)
        except ValueError:
            continue
    if head[:5] == b"%PDF-":
        return {"format": "pdf", "width": None, "height": None,
                "pages": head.count(b"/Type") > 0}
    return None


# ---------------------------------------------------------------- PNG 解码（退化路径）
def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter(raw, width, bpp, height):
    row_bytes = width * bpp
    out = bytearray()
    prev = bytearray(row_bytes)
    pos = 0
    for _ in range(height):
        f = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + row_bytes])
        pos += row_bytes
        if f == 1:
            for i in range(bpp, row_bytes):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif f == 2:
            for i in range(row_bytes):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif f == 3:
            for i in range(row_bytes):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif f == 4:
            for i in range(row_bytes):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(a, b, c)) & 0xFF
        out.extend(line)
        prev = line
    return bytes(out)


def decode_png(path, cap=50 * 1024 * 1024):
    """标准库解码 8-bit 非隔行 PNG；返回 {width,height,pixels}（pixels 为逐行 (r,g,b)）。"""
    size = os.path.getsize(path)
    if size > cap:
        raise ValueError("png too large: %d" % size)
    with open(path, "rb") as f:
        data = f.read()
    info = png_info(data)
    if info["bit_depth"] != 8:
        raise ValueError("bit_depth=%d not supported (8 only)" % info["bit_depth"])
    if info["interlace"] != 0:
        raise ValueError("interlaced PNG not supported")
    idat = b""
    palette = []
    for ctype, payload in _png_chunks(data):
        if ctype == b"IDAT":
            idat += payload
        elif ctype == b"PLTE":
            palette = [payload[i:i + 3] for i in range(0, len(payload) - 2, 3)]
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[info["color_type"]]
    w, h = info["width"], info["height"]
    raw = _unfilter(zlib.decompress(idat), w, channels, h)
    ct = info["color_type"]
    rows = []
    for y in range(h):
        row = []
        base = y * w * channels
        for x in range(w):
            o = base + x * channels
            if ct == 0:
                g = raw[o]
                rgb = (g, g, g)
            elif ct == 2:
                rgb = (raw[o], raw[o + 1], raw[o + 2])
            elif ct == 3:
                rgb = tuple(palette[raw[o]]) if palette else (raw[o],) * 3
            elif ct == 4:
                g = raw[o]
                rgb = (g, g, g)
            else:  # 6
                rgb = (raw[o], raw[o + 1], raw[o + 2])
            row.append(rgb)
        rows.append(row)
    return {"width": w, "height": h, "pixels": rows}


# ---------------------------------------------------------------- 输入发现
def discover_inputs(input_dir):
    case_path = task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["input_dir_missing:%s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in (".git",)]
        for name in files:
            p = os.path.join(root, name)
            low = name.lower()
            if low == "case.json" and case_path is None:
                case_path = p
            elif low == "task.md" and task_path is None:
                task_path = p
            ext = os.path.splitext(low)[1]
            if ext in IMAGE_EXTS or ext in DATA_EXTS:
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [], "contract_keys": [],
               "task": {"path": task_path, "bytes": 0}}
    if task_path and os.path.exists(task_path):
        ttext, tnote = read_text(task_path)
        summary["task"] = {"path": task_path,
                           "bytes": os.path.getsize(task_path),
                           "head": ttext[:400], "note": tnote}
    if case_path and os.path.exists(case_path):
        data, note = load_json(case_path)
        summary["case"] = {"path": case_path, "note": note}
        if isinstance(data, dict):
            summary["case_keys"] = sorted(data.keys())
            for k in ("case_id", "id", "caseId"):
                if data.get(k):
                    summary["case_id"] = str(data[k])
                    break
            oc = data.get("output_contract")
            if isinstance(oc, dict):
                summary["contract_keys"] = sorted(oc.keys())
                summary["output_contract"] = oc
    return summary


# ---------------------------------------------------------------- 骨架
def make_skeleton(summary):
    contract = summary.get("output_contract") or {}
    res = {
        "case_id": summary.get("case_id") or "unknown",
        "status": "partial",
    }
    # 完整回填 output_contract 全部键（缺值 null，不改名、不删键）
    for k in summary.get("contract_keys", []):
        res[k] = contract.get(k, None)
    for f in STD_FIELDS:
        res.setdefault(f, [])
    res.setdefault("runtime", {})
    res["runtime"].update({
        "started_at": now_iso(),
        "case_keys": summary.get("case_keys", []),
        "contract_keys": summary.get("contract_keys", []),
    })
    res["change_log"] = [{"time": now_iso(), "action": "scaffold",
                          "detail": "partial 骨架，先落盘后增量改进"}]
    return res


# ---------------------------------------------------------------- 子命令
def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, warnings = discover_inputs(a.input)
    summary = scan_case(case_path, task_path)
    res = make_skeleton(summary)
    if summary["case_id"] == "unknown":
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到或无法解析 /input/case.json",
            "impact": "无案例标识与 output_contract，无法定位任务",
            "mitigation": "补足输入后重跑 scaffold"})
    for w in warnings:
        res["degradations"].append({"item": "input", "reason": w})
    out_path = os.path.join(a.out, "result.json")
    if os.path.exists(out_path):
        prev, _ = load_json(out_path)
        if isinstance(prev, dict) and prev.get("status") == "complete":
            print(json.dumps({"ok": True, "skipped": True, "out": out_path},
                             ensure_ascii=False))
            return 0
    save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "contract_keys": res["runtime"]["contract_keys"],
                      "out": out_path}, ensure_ascii=False))
    return 0


def cmd_discover(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(a.input)
    items = []
    for m in sorted(set(materials)):
        info = image_info(m)
        rec = {"path": m, "rel": os.path.relpath(m, a.input),
               "bytes": os.path.getsize(m), "image": info}
        items.append(rec)
    report = {"case": scan_case(case_path, task_path),
              "materials": items, "warnings": warnings}
    save_json(os.path.join(a.work, "material_index.json"), report)
    print(json.dumps({"ok": True, "materials": len(items),
                      "images": [i["rel"] for i in items if i.get("image")],
                      "report": os.path.join(a.work, "material_index.json")},
                     ensure_ascii=False))
    return 0


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res, _ = load_json(a.result)
    if not isinstance(res, dict):
        print(json.dumps({"ok": False, "error": "result.json 不可解析"}, ensure_ascii=False))
        return 2
    if not a.deliverables or not os.path.exists(a.deliverables):
        print(json.dumps({"ok": False, "error": "deliverables.json 不存在"}, ensure_ascii=False))
        return 2
    dv, _ = load_json(a.deliverables)
    if not isinstance(dv, dict):
        print(json.dumps({"ok": False, "error": "deliverables.json 不可解析"}, ensure_ascii=False))
        return 2
    for f in STD_FIELDS + ["primary_outputs"]:
        if dv.get(f):
            res[f] = dv[f]
    custom = dv.get("custom") or {}
    if isinstance(custom, dict):
        for k, v in custom.items():
            if v is not None:
                res[k] = v
    if dv.get("case_id"):
        res["case_id"] = dv["case_id"]
    if dv.get("status") in ALLOWED_STATUS:
        res["status"] = dv["status"]
    log = res.setdefault("change_log", [])
    if not any(x.get("action") == "merge" for x in log):
        log.append({"time": now_iso(), "action": "merge",
                    "detail": "合并 deliverables.json 的产物/溯源/误差"})
    save_json(a.result, res)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "contract_filled": [k for k in res.get("runtime", {}).get("contract_keys", [])
                                          if res.get(k) not in (None, "", [])]},
                     ensure_ascii=False))
    return 0


def _file_ok(path):
    return os.path.exists(path) and os.path.getsize(path) > 0


def cmd_validate(a):
    res, note = load_json(a.result)
    errors, warns = [], []
    if not isinstance(res, dict):
        errors.append("result.json 缺失或不可解析 (%s)" % note)
        print(json.dumps({"ok": False, "errors": errors, "warnings": warns},
                         ensure_ascii=False))
        return 1
    if not res.get("case_id"):
        errors.append("case_id 缺失")
    if res.get("status") not in ALLOWED_STATUS:
        errors.append("status 非法: %r" % res.get("status"))
    contract_keys = (res.get("runtime") or {}).get("contract_keys") or []
    for k in contract_keys:
        if res.get(k) in (None, "", []):
            if res.get("status") == "complete":
                errors.append("output_contract 字段未填充: %s" % k)
            else:
                warns.append("output_contract 字段未填充（非 complete 可接受）: %s" % k)
    for group in ("editable_source_files", "export_files", "data_files", "primary_outputs"):
        for item in res.get(group) or []:
            p = item.get("path")
            if not p:
                warns.append("%s 项缺 path" % group)
                continue
            full = os.path.join(a.output_dir, os.path.basename(p)) \
                if not os.path.isabs(p) else p
            if not _file_ok(full):
                errors.append("产物不存在: %s" % full)
                continue
            low = p.lower()
            if low.endswith(".svg"):
                try:
                    ET.parse(full)
                except Exception as e:  # noqa: BLE001
                    errors.append("SVG 不可解析 %s: %s" % (p, e))
            elif low.endswith(".pdf"):
                with open(full, "rb") as f:
                    if f.read(5) != b"%PDF-":
                        errors.append("PDF 头非法: %s" % p)
            elif low.endswith((".png",)):
                with open(full, "rb") as f:
                    if f.read(8) != PNG_SIG:
                        errors.append("PNG 头非法: %s" % p)
            elif low.endswith(".csv"):
                try:
                    with open(full, newline="", encoding="utf-8-sig") as f:
                        rd = csv.reader(f)
                        rows = sum(1 for _ in rd)
                    if rows < 2:
                        warns.append("CSV 仅 %d 行（可能缺数据）: %s" % (rows, p))
                except Exception as e:  # noqa: BLE001
                    errors.append("CSV 不可读 %s: %s" % (p, e))
    for i, ev in enumerate(res.get("evidence_map") or []):
        if not ev.get("locator") and not ev.get("quote"):
            warns.append("evidence_map[%d] 缺 locator/quote" % i)
    for i, pr in enumerate(res.get("provenance") or []):
        if not pr.get("source_ref"):
            warns.append("provenance[%d] 缺 source_ref" % i)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warns},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_pngdecode(a):
    if not a.path or not os.path.exists(a.path):
        print(json.dumps({"ok": False, "error": "PNG 不存在"}, ensure_ascii=False))
        return 2
    try:
        out = decode_png(a.path)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    px = out["pixels"]
    n = out["width"] * out["height"]
    flat = [v for row in px for v in row]
    gray = [sum(v) / 3 for v in flat]
    print(json.dumps({"ok": True, "width": out["width"], "height": out["height"],
                      "mean_rgb": [round(sum(v[i] for v in flat) / max(n, 1), 2)
                                   for i in range(3)],
                      "gray_min": round(min(gray), 2), "gray_max": round(max(gray), 2)},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="曲线图片数据恢复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common])
    s.set_defaults(func=cmd_scaffold)

    d = sub.add_parser("discover", parents=[common])
    d.set_defaults(func=cmd_discover)

    m = sub.add_parser("merge", parents=[common])
    m.add_argument("--result", required=True)
    m.add_argument("--deliverables", required=True)
    m.set_defaults(func=cmd_merge)

    v = sub.add_parser("validate", parents=[common])
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    p = sub.add_parser("pngdecode", parents=[common])
    p.add_argument("--path", required=True)
    p.set_defaults(func=cmd_pngdecode)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
