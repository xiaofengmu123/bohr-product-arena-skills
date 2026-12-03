#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 自检：空输入/坏 JSON/合成案例/幂等四类健壮性验证。

纯临时目录运行，不产生正式测试产物；退出码 0 表示全部通过，非 0 表示存在失败。
只验证「结构 / 魔数 / 定位 / 溢出启发式 / 幂等」等确定性行为，
渲染质量与学术语义正确性仍属人工复核边界（见 references/checklist.md）。
"""
from __future__ import annotations

import io
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True)


def make_case(tmp, name, files=None, case_text=None):
    d = os.path.join(tmp, name)
    for sub in ("input", "output", "work"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    if files:
        for rel, content in files.items():
            p = os.path.join(d, "input", rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            mode = "wb" if isinstance(content, bytes) else "w"
            kw = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
            with open(p, mode, **kw) as fh:
                fh.write(content)
    if case_text is not None:
        with open(os.path.join(d, "input", "case.json"), "w", encoding="utf-8") as fh:
            fh.write(case_text)
    return d


def check(cond, msg, failures):
    print(("PASS  " if cond else "FAIL  ") + msg)
    if not cond:
        failures.append(msg)


def minimal_pptx():
    """在内存构造一个最小可解析 pptx（母版→版式→页继承关系完整）。"""
    def xml(name, body):
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + body).encode("utf-8")

    ns_p = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    ns_a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    ns_r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    files = {
        "[Content_Types].xml": xml("ct", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'),
        "_rels/.rels": xml("rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'),
        "ppt/presentation.xml": xml("pres", '<p:presentation %s %s %s/>' % (ns_p, ns_a, ns_r)),
        "ppt/_rels/presentation.xml.rels": xml("rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'),
        "ppt/slideMasters/slideMaster1.xml": xml("m", '<p:sldMaster %s %s %s/>' % (ns_p, ns_a, ns_r)),
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": xml("rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'),
        "ppt/slideLayouts/slideLayout1.xml": xml("l", '<p:sldLayout %s %s %s type="title"/>' % (ns_p, ns_a, ns_r)),
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": xml(
            "rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
            '</Relationships>'),
        "ppt/slides/slide1.xml": xml("s", '<p:sld %s %s %s><p:cSld><p:spTree>'
                                     '<p:sp><p:nvSpPr><p:nvPr><p:ph type="ctrTitle" idx="0"/>'
                                     '</p:nvPr></p:nvSpPr></p:sp></p:spTree></p:cSld></p:sld>'
                                     % (ns_p, ns_a, ns_r)),
        "ppt/slides/_rels/slide1.xml.rels": xml(
            "rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
            '</Relationships>'),
    }
    return files


def main():
    failures = []
    tmp = tempfile.mkdtemp(prefix="selftest_slides_")
    try:
        # ---- 1) 空输入：退出码 0，status=insufficient_evidence，不崩溃 ----
        d = make_case(tmp, "empty")
        r = run(["--phase", "all", "--input", os.path.join(d, "input"),
                 "--output", os.path.join(d, "output"), "--work", os.path.join(d, "work")])
        check(r.returncode == 0, "空输入：退出码 0", failures)
        obj = json.loads((r.stdout or "").strip() or "{}")
        check(obj.get("status") == "insufficient_evidence",
              "空输入：status=insufficient_evidence", failures)
        res = None
        with open(os.path.join(d, "output", "result.json"), encoding="utf-8") as fh:
            res = json.load(fh)
        check(res.get("case_id") and res.get("sources") is not None,
              "空输入：case_id 与 sources 字段存在", failures)

        # ---- 2) 坏 JSON：退出码 0，errors 记录且不崩溃 ----
        d = make_case(tmp, "badjson", case_text="{ not valid json ")
        r = run(["--phase", "all", "--input", os.path.join(d, "input"),
                 "--output", os.path.join(d, "output"), "--work", os.path.join(d, "work")])
        check(r.returncode == 0, "坏 JSON：退出码 0", failures)
        with open(os.path.join(d, "output", "result.json"), encoding="utf-8") as fh:
            res = json.load(fh)
        check(any(e.get("code") == "bad_case_json" for e in res.get("errors", [])),
              "坏 JSON：errors 含 bad_case_json", failures)

        # ---- 3) 合成案例：init→evidence→validate→finalize 全流程 ----
        pptx = minimal_pptx()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, content in pptx.items():
                z.writestr(name, content)
        case = json.dumps({"case_id": "synthetic-1", "id": "synthetic-1",
                           "output_contract": {}})
        d = make_case(tmp, "synthetic", files={
            "materials/paper.txt": "背景：本工作提出一种新方法，用于研究 A 与 B 的关系。",
            "materials/template.pptx": buf.getvalue(),
            "task.md": "challenge_id: `ppt-test`\n",
        }, case_text=case)
        r = run(["--phase", "all", "--input", os.path.join(d, "input"),
                 "--output", os.path.join(d, "output"), "--work", os.path.join(d, "work"),
                 "--pptx", os.path.join(d, "input", "materials", "template.pptx")])
        check(r.returncode == 0, "合成案例：全流程退出码 0", failures)
        with open(os.path.join(d, "output", "result.json"), encoding="utf-8") as fh:
            res = json.load(fh)
        check(res.get("case_id") == "synthetic-1", "合成案例：case_id 正确", failures)
        check(res.get("render_record", {}).get("integrity", {}).get("inheritance_ok") is True,
              "合成案例：pptx 继承关系通过", failures)
        check(isinstance(res.get("rubric_map"), dict), "合成案例：rubric_map 存在", failures)

        # ---- 4) 幂等：init 两次 change_log 不重复 ----
        d = make_case(tmp, "idempotent", case_text='{"case_id":"idem-1"}')
        for _ in range(2):
            r = run(["--phase", "init", "--input", os.path.join(d, "input"),
                     "--output", os.path.join(d, "output"), "--work", os.path.join(d, "work")])
        with open(os.path.join(d, "output", "result.json"), encoding="utf-8") as fh:
            res = json.load(fh)
        inits = [c for c in res.get("change_log", []) if c.get("phase") == "init"
                 and "partial" in c.get("detail", "")]
        check(len(inits) == 1, "幂等：init change_log 去重", failures)

        # ---- 5) 溢出启发式确定性 ----
        spec = importlib.util.spec_from_file_location("core_impl", os.path.join(HERE, "core_impl.py"))
        core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(core)
        est = core.estimate_overflow("这是一段很长很长的中文文本" * 60, 18, 8.0, 3.0)
        check(est["overflow"] is True and est["ratio"] is not None,
              "溢出启发式：长文本判溢出", failures)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print("FAILED: %d 项" % len(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
