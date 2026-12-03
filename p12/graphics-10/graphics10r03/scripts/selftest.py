#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 包自检与确定性验证（仅 Python 标准库）。

从包根目录运行：
    python -B scripts/selftest.py      # 退出码 0 表示通过

覆盖：
1. 结构检查：SKILL.md frontmatter（name/description/version）、脚本数、参考文件数。
2. 语法检查：所有 scripts/*.py 通过 ast 解析。
3. 端到端确定性：在临时目录用【合成】fixture 跑两次完整管线，
   断言 figure.svg / figure.png / figure.pdf 字节一致，
   且 result.json 在剥离三个墙钟字段后内容一致。
4. 自检产物写入临时目录并自动清理，不在包内留下正式答案。
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
MAIN = os.path.join(SCRIPTS, "main.py")

VOLATILE_KEYS = ("started_at", "finished_at")


def strip_volatile(obj):
    """深拷贝并剥离墙钟字段（runtime.started_at/finished_at, change_log[].time）。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in VOLATILE_KEYS:
                continue
            # change_log 条目形如 {seq, time, action, detail}，仅剥离 time
            if k == "time" and "action" in obj and "seq" in obj:
                continue
            out[k] = strip_volatile(v)
        return out
    if isinstance(obj, list):
        return [strip_volatile(v) for v in obj]
    return obj


def check_frontmatter():
    md = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(md):
        return False, "SKILL.md 缺失"
    with open(md, "r", encoding="utf-8") as f:
        head = f.read(4000)
    for key in ("name:", "description:", "version:"):
        if key not in head:
            return False, "SKILL.md frontmatter 缺 %s" % key
    return True, ""


def check_structure():
    py_files = sorted(f for f in os.listdir(SCRIPTS) if f.endswith(".py"))
    if not (1 <= len(py_files) <= 3):
        return False, "scripts/*.py 数量应为 1-3，实际 %d" % len(py_files)
    ref_dir = os.path.join(ROOT, "references")
    refs = ([f for f in os.listdir(ref_dir) if f.endswith(".md")]
            if os.path.isdir(ref_dir) else [])
    if len(refs) > 2:
        return False, "references/*.md 数量应 0-2，实际 %d" % len(refs)
    return True, ""


def check_syntax():
    for f in sorted(os.listdir(SCRIPTS)):
        if not f.endswith(".py"):
            continue
        p = os.path.join(SCRIPTS, f)
        try:
            with open(p, "r", encoding="utf-8") as fh:
                ast.parse(fh.read())
        except SyntaxError as exc:
            return False, "%s 语法错误: %s" % (f, exc)
    return True, ""


SYNTHETIC_SPEC = {
    "meta": {"title": "selftest-synthetic-figure", "width": 320, "height": 200,
             "dpi": 300, "background": "#ffffff", "png_scale": 1.0},
    "layers": [{"id": "main", "label": "main", "visible": True, "z": 0}],
    "elements": [
        {"id": "n1", "kind": "rect", "layer": "main", "x": 20, "y": 20, "w": 120,
         "h": 60, "fill": "#cfe2f3", "stroke": "#333333", "stroke_width": 2,
         "evidence_id": "ev1", "source_ref": "material.txt"},
        {"id": "t1", "kind": "text", "layer": "main", "x": 20, "y": 150,
         "text": "Selftest 123", "font_size": 20, "anchor": "start",
         "fill": "#111111"},
        {"id": "a1", "kind": "arrow", "layer": "main", "x1": 180, "y1": 60,
         "x2": 280, "y2": 60, "stroke": "#c00000", "stroke_width": 2},
    ],
}

SYNTHETIC_EVIDENCE = [
    {"id": "ev1", "claim_kind": "entity", "claim": "n1 is a synthetic test entity",
     "source_ref": "material.txt", "locator": {"line": 1},
     "quote": "synthetic test entity", "status": "confirmed", "maps_to": ["n1"]},
]


def build_fixture(root):
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    for d in (inp, out, work):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "selftest-001",
                   "output_contract": {"case_id": "string", "status": "string",
                                       "primary_outputs": "array",
                                       "evidence_map": "array"}}, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 合成自检用例\n\n仅用于 selftest，不构成正式答案。\n")
    with open(os.path.join(inp, "material.txt"), "w", encoding="utf-8") as f:
        f.write("synthetic test entity\n")
    with open(os.path.join(work, "figure_spec.json"), "w", encoding="utf-8") as f:
        json.dump(SYNTHETIC_SPEC, f, ensure_ascii=False, sort_keys=True)
    with open(os.path.join(work, "evidence_map.json"), "w", encoding="utf-8") as f:
        json.dump(SYNTHETIC_EVIDENCE, f, ensure_ascii=False, sort_keys=True)
    return inp, out, work


def run_once(root):
    inp, out, work = build_fixture(root)
    env = dict(os.environ)
    def call(*args):
        r = subprocess.run([sys.executable, MAIN, *args], cwd=ROOT, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        if r.returncode != 0:
            raise RuntimeError("cmd %s exit=%d stderr=%s" % (args, r.returncode,
                                                             r.stderr.decode("utf-8", "replace")[:500]))
    call("scaffold", "--input", inp, "--out", out, "--work", work)
    call("extract", "--input", inp, "--out", out, "--work", work)
    call("render", "--spec", os.path.join(work, "figure_spec.json"),
         "--svg", os.path.join(out, "figure.svg"))
    call("export", "--svg", os.path.join(out, "figure.svg"),
         "--spec", os.path.join(work, "figure_spec.json"),
         "--out", out, "--work", work, "--engine", "builtin")
    call("finalize", "--result", os.path.join(out, "result.json"),
         "--evidence", os.path.join(work, "evidence_map.json"),
         "--spec", os.path.join(work, "figure_spec.json"),
         "--work", work)
    return out


def snapshot(out):
    art = {}
    for f in ("figure.svg", "figure.png", "figure.pdf"):
        p = os.path.join(out, f)
        with open(p, "rb") as fh:
            art[f] = fh.read()
    with open(os.path.join(out, "result.json"), "r", encoding="utf-8") as fh:
        res = json.load(fh)
    return art, res


def main():
    failures = []
    for fn, label in ((check_frontmatter, "frontmatter"), (check_structure, "structure"),
                      (check_syntax, "syntax")):
        ok, msg = fn()
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, msg or ""))
        if not ok:
            failures.append(label)

    tmp = tempfile.mkdtemp(prefix="selftest_graphics_")
    try:
        out1 = run_once(os.path.join(tmp, "r1"))
        out2 = run_once(os.path.join(tmp, "r2"))
        art1, res1 = snapshot(out1)
        art2, res2 = snapshot(out2)
        for f in ("figure.svg", "figure.png", "figure.pdf"):
            ok = art1[f] == art2[f]
            print("[%s] 产物字节一致 %s (%d bytes)" % ("PASS" if ok else "FAIL",
                                                       f, len(art1[f])))
            if not ok:
                failures.append("determinism:" + f)
        norm1 = canonical(strip_volatile(res1))
        norm2 = canonical(strip_volatile(res2))
        ok = norm1 == norm2
        print("[%s] result.json 内容一致（剥离墙钟字段）" % ("PASS" if ok else "FAIL"))
        if not ok:
            failures.append("determinism:result.json")
        fp_ok = res1.get("runtime", {}).get("build_fingerprint") == \
            res2.get("runtime", {}).get("build_fingerprint")
        print("[%s] build_fingerprint 一致" % ("PASS" if fp_ok else "FAIL"))
        if not fp_ok:
            failures.append("fingerprint")
        status_ok = res1.get("status") == "complete" and res2.get("status") == "complete"
        print("[%s] status=complete" % ("PASS" if status_ok else "FAIL"))
        if not status_ok:
            failures.append("status")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("SELFTEST FAILED: %s" % ", ".join(failures))
        return 1
    print("SELFTEST PASSED")
    return 0


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


if __name__ == "__main__":
    sys.exit(main())
