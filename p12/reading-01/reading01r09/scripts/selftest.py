#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-pdf-read-lite 自检脚本：在临时目录内跑 4 组真实场景并断言。

场景：
  A 空输入目录         -> status=insufficient_evidence，退出码 0
  B 坏 JSON case.json  -> 合法 result.json，退出码 0
  C 缺输入目录         -> 合法 result.json，退出码 0
  D 正常输入(含两栏块)-> bootstrap + layout + verify 全通过

只用标准库；不预写正式答案；断言基于脚本真实运行结果，非伪造。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

GOOD_CASE = {
    "case_id": "demo-001",
    "output_contract": {
        "answer": "placeholder", "extracted_tables": [], "summary": "placeholder",
    },
}

BLOCKS = [
    {"page": 1, "x0": 72, "top": 40, "x1": 540, "bottom": 60, "text": "Running Title Here"},
    {"page": 1, "x0": 72, "top": 90, "x1": 540, "bottom": 110, "text": "Full-width Abstract text."},
    {"page": 1, "x0": 72, "top": 130, "x1": 300, "bottom": 160, "text": "1 Introduction"},
    {"page": 1, "x0": 72, "top": 170, "x1": 300, "bottom": 200, "text": "Left column paragraph one."},
    {"page": 1, "x0": 320, "top": 130, "x1": 540, "bottom": 160, "text": "2 Methods"},
    {"page": 1, "x0": 320, "top": 170, "x1": 540, "bottom": 200, "text": "Right column paragraph one."},
    {"page": 1, "x0": 72, "top": 700, "x1": 540, "bottom": 720, "text": "Page number 1"},
]


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args, cwd=cwd,
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def scenario(name, prepare, check):
    root = tempfile.mkdtemp(prefix="sci-read-lite-")
    inp, out, work = prepare(root)
    proc = run(["bootstrap", "--input", inp, "--output", out, "--work", work])
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    ok, detail = check(res, proc, root, out, work)
    print("%s: %s  %s" % ("PASS" if ok else "FAIL", name, detail))
    return ok


def s_empty(root):
    """有效 case.json + task.md，但无 PDF（材料不足）。"""
    inp, out, work = [os.path.join(root, x) for x in ("in", "out", "work")]
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)
    json.dump(GOOD_CASE, open(os.path.join(inp, "case.json"), "w", encoding="utf-8"))
    open(os.path.join(inp, "task.md"), "w", encoding="utf-8").write("# demo task")
    return inp, out, work


def s_bad(root):
    inp, out, work = s_empty(root)
    open(os.path.join(inp, "case.json"), "w", encoding="utf-8").write("this is not json")
    open(os.path.join(inp, "task.md"), "w", encoding="utf-8").write("# demo task")
    return inp, out, work


def s_missing(root):
    return os.path.join(root, "no-such-in"), os.path.join(root, "out"), os.path.join(root, "work")


def s_good(root):
    inp, out, work = s_empty(root)
    json.dump(GOOD_CASE, open(os.path.join(inp, "case.json"), "w", encoding="utf-8"))
    open(os.path.join(inp, "task.md"), "w", encoding="utf-8").write("# demo task")
    with open(os.path.join(inp, "paper.pdf"), "wb") as f:
        f.write(b"%PDF-1.4 demo")
    with open(os.path.join(work, "blocks.jsonl"), "w", encoding="utf-8") as f:
        for b in BLOCKS:
            f.write(json.dumps(b) + "\n")
    return inp, out, work


def check_status(expect):
    def _c(res, proc, root, out, work):
        ok = res.get("status") == expect and proc.returncode == 0
        return ok, "status=%s rc=%d" % (res.get("status"), proc.returncode)
    return _c


def check_good(res, proc, root, out, work):
    if res.get("status") not in ("partial", "insufficient_evidence"):
        return False, "unexpected status=%s" % res.get("status")
    for k in ("answer", "extracted_tables", "summary"):
        if k not in res:
            return False, "missing contract field %s" % k
    lp = run(["layout", "--input", os.path.join(root, "in"), "--output", out, "--work", work])
    if lp.returncode != 0:
        return False, "layout rc=%d" % lp.returncode
    recs = json.load(open(os.path.join(out, "reading_order.json"), encoding="utf-8"))["records"]
    texts = [r["text"] for r in recs]
    # 关键断言：页眉在题名/正文前，左栏在右栏前，页脚在最后
    if texts[-1] != "Page number 1":
        return False, "footer not last"
    li, ri = texts.index("Left column paragraph one."), texts.index("Right column paragraph one.")
    hi = texts.index("Running Title Here")
    if not (hi < li < ri):
        return False, "reading order wrong (header/left/right)"
    vp = run(["verify", "--input", os.path.join(root, "in"), "--output", out, "--work", work])
    return vp.returncode == 0, "verify rc=%d records=%d" % (vp.returncode, len(recs))


def main() -> int:
    cases = [
        ("A 空输入目录", s_empty, check_status("insufficient_evidence")),
        ("B 坏 JSON", s_bad, check_status("input_error")),
        ("C 缺输入目录", s_missing, check_status("input_error")),
        ("D 正常输入", s_good, check_good),
    ]
    results = [scenario(*c) for c in cases]
    print("selftest: %d/%d passed" % (sum(results), len(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
