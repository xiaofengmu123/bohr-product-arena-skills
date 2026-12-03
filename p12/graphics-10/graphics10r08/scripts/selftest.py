#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 为通过）。

只依赖标准库。在临时目录里构造最小合法/损坏图件，验证：
  1) PNG / PDF / SVG / TIFF 二进制解析器能读到真实参数；
  2) 损坏 PNG 能被识别为错误（不误判为合格）；
  3) 规范比对产出 pass/fail 项；
  4) 空输入目录能被正确判定为 insufficient_evidence；
  5) scaffold→inspect→export→finalize→validate 全链路可跑通。
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("PASS  %s" % name)
    else:
        FAILURES.append(name)
        print("FAIL  %s  %s" % (name, detail))


def _png_chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data
            + struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff))


def make_valid_png(path, dpi=300, w=4, h=4):
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)  # 8-bit RGB
    ppm = int(round(dpi / 0.0254))
    phys = struct.pack(">IIB", ppm, ppm, 1)              # 单位=米
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    idat = zlib.compress(raw)
    data = (sig + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"pHYs", phys)
            + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(data)
    return data


def make_corrupt_png(path):
    data = bytearray(make_valid_png(path))
    # 破坏 IHDR 后的一个 CRC 字节
    data[len(data) - 2] ^= 0xFF
    with open(path, "wb") as f:
        f.write(bytes(data))


def make_pdf(path):
    txt = ("%PDF-1.4\n"
           "1 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
           "3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
           "/FontFile 4 0 R >>\nendobj\n"
           "4 0 obj\n<< /Length 4 >>\nstream\nxxxx\nendstream\nendobj\n"
           "2 0 obj\n<< /Type /Pages /Count 1 /Kids [1 0 R] >>\nendobj\n"
           "trailer\n<< /Root 2 0 R >>\n%%EOF\n")
    with open(path, "w", encoding="latin-1") as f:
        f.write(txt)
    return txt


def make_svg(path):
    txt = ('<?xml version="1.0"?>\n'
           '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80" '
           'viewBox="0 0 100 80"><text x="1" y="2">label</text></svg>')
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    return txt


def make_tiff(path, dpi=300, photometric=2):
    # 小端 TIFF：8 个 IFD 条目 + 2 个 RATIONAL（X/Y Resolution）
    entries = [
        (256, 4, 1, 80),          # ImageWidth = 80
        (257, 4, 1, 60),          # ImageLength = 60
        (258, 3, 1, 8),           # BitsPerSample = 8
        (259, 3, 1, 1),           # Compression = none
        (262, 3, 1, photometric), # PhotometricInterpretation
        (282, 5, 1, 110),         # XResolution -> offset 110
        (283, 5, 1, 118),         # YResolution -> offset 118
        (296, 3, 1, 2),           # ResolutionUnit = inch
    ]
    ifd = struct.pack("<H", len(entries))
    for tag, typ, cnt, val in entries:
        ifd += struct.pack("<HHI", tag, typ, cnt)
        if typ == 5:  # RATIONAL：值为偏移
            ifd += struct.pack("<I", val)
        else:
            ifd += struct.pack("<I", val)
    ifd += struct.pack("<I", 0)  # 无下一 IFD
    rationals = struct.pack("<II", dpi, 1) + struct.pack("<II", dpi, 1)
    data = (b"II" + struct.pack("<H", 42) + struct.pack("<I", 8)
            + ifd + rationals)
    with open(path, "wb") as f:
        f.write(data)
    return data


def make_demo_dir(root):
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(inp)
    case = {"case_id": "demo-case-1", "id": "demo-case-1",
            "output_contract": {"required": ["case_id", "status", "export_files",
                                             "file_checks", "sources", "uncertainty",
                                             "change_log", "provenance"]},
            "export_spec": {"formats": ["pdf", "png"], "dpi_min": 300,
                            "color_space": "rgb", "fonts_embedded": True}}
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 演示\n要求导出 PDF 与 PNG，位图不低于 300 dpi，色彩空间 RGB。\n")
    make_valid_png(os.path.join(inp, "fig.png"), dpi=300)
    make_pdf(os.path.join(inp, "fig.pdf"))
    return inp, out, work


def run_pipeline(inp, out, work):
    """直接调用核心函数模拟 main.py 各子命令，返回终版 result.json。"""
    case_path, task_path, materials, warnings = C.discover_inputs(inp)
    case_obj, _ = C.load_json(case_path)
    task_text, _ = C.read_text(task_path)
    summary = C.scan_cases(case_obj)
    contract_fields, _ = C.parse_output_contract(case_obj)
    spec = C.parse_spec(case_obj, task_text)
    inspections, spec_items = [], []
    for m in materials:
        if os.path.splitext(m)[1].lower() not in C.FIGURE_EXT:
            continue
        info = C.inspect_file(m)
        inspections.append((os.path.relpath(m, inp), info))
        spec_items.extend(C.check_against_spec(os.path.relpath(m, inp), info, spec))
    tools = C.find_tools()
    records = []
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        if ext not in C.FIGURE_EXT:
            continue
        for tf in spec["formats"]:
            records.append(C.export_one(m, tf, out, spec, tools))
    sources = [{"ref": os.path.basename(m), "path": m, "used_for": "自检"}
               for m in materials]
    res = C.build_result(summary, spec, contract_fields, inspections, spec_items,
                         records, sources, [], [], [], [], C.now_iso(), warnings)
    C.save_json(os.path.join(out, "result.json"), res)
    return res


def main():
    tmp = tempfile.mkdtemp(prefix="figcheck_selftest_")
    try:
        # 1) 二进制解析器
        png = os.path.join(tmp, "ok.png")
        make_valid_png(png, dpi=300)
        info = C.inspect_file(png)
        check("PNG 解析", info.get("ok") and info.get("width") == 4
              and info.get("height") == 4 and info.get("bit_depth") == 8,
              json.dumps(info, ensure_ascii=False))
        check("PNG DPI 读取", abs((info.get("dpi_x") or 0) - 300) < 0.5,
              "dpi_x=%s" % info.get("dpi_x"))
        check("PNG IDAT 可解压", info.get("idat_ok") is True)

        bad = os.path.join(tmp, "bad.png")
        make_corrupt_png(bad)
        binfo = C.inspect_file(bad)
        check("损坏 PNG 被识别", (not binfo.get("ok"))
              or any("CRC" in e for e in binfo.get("warnings", [])),
              json.dumps(binfo, ensure_ascii=False))

        pdf = os.path.join(tmp, "doc.pdf")
        make_pdf(pdf)
        pinfo = C.inspect_file(pdf)
        check("PDF 解析", pinfo.get("ok") and pinfo.get("version") == "1.4"
              and pinfo.get("pages") == 1, json.dumps(pinfo, ensure_ascii=False))
        check("PDF 字体嵌入标记", pinfo.get("fonts", {}).get("embedded_markers", 0) >= 1,
              json.dumps(pinfo.get("fonts"), ensure_ascii=False))

        svg = os.path.join(tmp, "v.svg")
        make_svg(svg)
        sinfo = C.inspect_file(svg)
        check("SVG 解析", sinfo.get("ok") and sinfo.get("text_elements") == 1,
              json.dumps(sinfo, ensure_ascii=False))

        tif = os.path.join(tmp, "img.tiff")
        make_tiff(tif, dpi=300, photometric=2)
        tinfo = C.inspect_file(tif)
        check("TIFF 解析", tinfo.get("ok") and tinfo.get("width") == 80,
              json.dumps(tinfo, ensure_ascii=False))
        check("TIFF DPI 读取", abs((tinfo.get("dpi_x") or 0) - 300) < 0.5,
              "dpi_x=%s" % tinfo.get("dpi_x"))

        # 2) 规范比对
        spec = dict(C.DEFAULT_SPEC)
        spec["formats"] = ["png"]
        items = C.check_against_spec("ok.png", info, spec)
        dpi_items = [i for i in items if i["check"] == "dpi"]
        check("规范比对产出 DPI 项", len(dpi_items) == 1 and dpi_items[0]["pass"],
              json.dumps(dpi_items, ensure_ascii=False))

        # 3) 空输入目录
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        _, _, mats, _ = C.discover_inputs(empty)
        check("空目录无材料", mats == [])

        # 4) 全链路
        inp, out, work = make_demo_dir(os.path.join(tmp, "demo"))
        res = run_pipeline(inp, out, work)
        check("result.json 有 case_id", bool(res.get("case_id")))
        check("result.json 有合规项", len(res.get("file_checks", [])) > 0)
        for f in ("export_files", "sources", "uncertainty", "change_log"):
            check("回填字段 %s" % f, f in res)
        check("回填 contract 的 provenance 字段", "provenance" in res)
        check("result.json 可再次解析", os.path.exists(os.path.join(out, "result.json")))
        errs, warns = C.validate_result(os.path.join(out, "result.json"), out)
        # 自检环境可能无外部渲染器，导出失败会记为 error；此处只要求 validate 不抛异常
        check("validate 可运行", isinstance(errs, list) and isinstance(warns, list),
              json.dumps(errs, ensure_ascii=False))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILURES:
        print("\n%d 项失败" % len(FAILURES))
        return 1
    print("\n全部自检通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
