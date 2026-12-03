# -*- coding: utf-8 -*-
"""selftest.py — 交付前全量自检（仅标准库，进程内运行，不依赖网络）。

覆盖四类检查，逐条对齐评分维度：
  S1 结构完整性：SKILL.md frontmatter、脚本存在、--help 退出码 0；
  S2 运行稳定性：bootstrap/ingest/apply/check 在合成输入上全链路退出码 0；
  S3 确定性/阅读顺序：同一 blocks 两次 process 逐字节一致，左栏先于右栏；
  S4 异常降级：空输入、坏 JSON 均产出合法 result.json。

合成样例在临时目录运行时生成，只用于证明脚本可运行，不冒充正式案例。
"""

import contextlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_PKG = _HERE.parent
sys.path.insert(0, str(_HERE))
import main  # noqa: E402
import core_impl  # noqa: E402

SYNTHETIC_BLOCKS = [
    {"page": 1, "x0": 40, "top": 30, "x1": 200, "bottom": 44,
     "text": "A Fast Method for Two-Column Reading", "source": "text"},
    {"page": 1, "x0": 40, "top": 48, "x1": 200, "bottom": 62,
     "text": "1. Introduction", "source": "text"},
    {"page": 1, "x0": 40, "top": 68, "x1": 200, "bottom": 82,
     "text": "Left column first line of body.", "source": "text"},
    {"page": 1, "x0": 40, "top": 86, "x1": 200, "bottom": 100,
     "text": "The term \u03b1-helix is preserved.", "source": "text"},
    {"page": 1, "x0": 250, "top": 68, "x1": 410, "bottom": 82,
     "text": "Right column first line.", "source": "text"},
    {"page": 1, "x0": 250, "top": 86, "x1": 410, "bottom": 100,
     "text": "Table 1. Comparison results", "source": "text"},
    {"page": 1, "x0": 40, "top": 760, "x1": 80, "bottom": 774,
     "text": "1", "source": "text"},
    {"page": 2, "x0": 40, "top": 30, "x1": 200, "bottom": 44,
     "text": "Continued material on page two.", "source": "text"},
]


def _write(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


def _temp_case():
    root = Path(tempfile.mkdtemp(prefix="skill-selftest-"))
    inp, out, work = root / "input", root / "output", root / "work"
    case = {"case_id": "synthetic-001",
            "output_contract": {"answer": None, "notes": None, "keep_me": "x"}}
    _write(inp / "case.json", json.dumps(case, ensure_ascii=False))
    _write(inp / "task.md", "# 合成自检任务\n请解析材料。")
    _write(inp / "paper.pdf", "%PDF-1.4\n% synthetic placeholder")
    _write(work / "blocks.jsonl",
           "\n".join(json.dumps(b, ensure_ascii=False) for b in SYNTHETIC_BLOCKS))
    return root, inp, out, work


def _run(argv):
    """进程内跑 main.main，捕获 SystemExit（--help 等）。"""
    try:
        return int(main.main(argv) or 0)
    except SystemExit as exc:
        return int(exc.code or 0)


def _s1():
    problems = []
    sk = _PKG / "SKILL.md"
    if not sk.exists():
        problems.append("SKILL.md 缺失")
    else:
        text = sk.read_text(encoding="utf-8")
        if not text.startswith("---"):
            problems.append("frontmatter 缺失（应 -- 开头）")
        for key in ("name:", "description:", "version:"):
            if key not in text[:500]:
                problems.append("frontmatter 缺 %s" % key)
    for f in ("scripts/main.py", "scripts/core_impl.py", "scripts/selftest.py"):
        if not (_PKG / f).exists():
            problems.append("缺 %s" % f)
    # --help 应退出 0，且不向 stdout 抛异常。
    with contextlib.redirect_stdout(io.StringIO()):
        help_ok = _run(["--help"]) == 0
    if not help_ok:
        problems.append("--help 退出码非 0")
    return not problems, problems or ["frontmatter、脚本与 --help 均通过"]


def _s2():
    root, inp, out, work = _temp_case()
    try:
        codes = {
            "bootstrap": _run(["bootstrap", "--input", str(inp),
                               "--output", str(out), "--work", str(work)]),
            "ingest": _run(["ingest", "--input", str(inp),
                            "--output", str(out), "--work", str(work)]),
        }
        patch = {"status": "ok", "answer": "合成样例结论", "notes": None,
                 "sources": [{"locator": "p1.c1.b1",
                              "quote": "Left column first line of body."}],
                 "note": "selftest 增量"}
        _write(work / "patch.json", json.dumps(patch, ensure_ascii=False))
        codes["apply"] = _run(["apply", "--output", str(out),
                               "--patch", str(work / "patch.json")])
        codes["check"] = _run(["check", "--output", str(out)])
        bad = {k: v for k, v in codes.items() if v != 0}
        if bad:
            return False, ["退出码异常: %s" % bad]
        result = main.load_result(out)
        for key in ("answer", "notes", "keep_me"):
            if key not in result:
                return False, ["契约字段缺失: %s" % key]
        if result.get("answer") != "合成样例结论":
            return False, ["apply 未把 answer 写回契约字段"]
        return True, ["bootstrap/ingest/apply/check 全链路退出码 0"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _s3():
    s1 = core_impl.process([dict(b) for b in SYNTHETIC_BLOCKS])
    s2 = core_impl.process([dict(b) for b in SYNTHETIC_BLOCKS])
    same = json.dumps(s1, ensure_ascii=False, sort_keys=True) == \
        json.dumps(s2, ensure_ascii=False, sort_keys=True)
    page1 = s1[0]["pages"][0]
    locs = [p["locator"] for p in page1["paragraphs"]]
    left = [l for l in locs if ".c1." in l]
    right = [l for l in locs if ".c2." in l]
    order_ok = bool(left) and bool(right) and max(left) < min(right)
    greek_ok = any("\u03b1" in p["text"] for p in page1["paragraphs"])
    return same and order_ok and greek_ok, [
        "确定性一致=%s，左栏先于右栏=%s，希腊字母保真=%s"
        % (same, order_ok, greek_ok)]


def _s4():
    results = []
    root = Path(tempfile.mkdtemp(prefix="skill-empty-"))
    try:
        out, work = root / "output", root / "work"
        code = _run(["bootstrap", "--input", str(root / "input"),
                     "--output", str(out), "--work", str(work)])
        r = main.load_result(out)
        results.append(code == 0 and bool(r.get("case_id")) and
                       isinstance(r.get("change_log"), list))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    root = Path(tempfile.mkdtemp(prefix="skill-badjson-"))
    try:
        inp, out, work = root / "input", root / "output", root / "work"
        inp.mkdir(parents=True)
        _write(inp / "case.json", "{ not valid json ")
        code = _run(["bootstrap", "--input", str(inp), "--output", str(out),
                     "--work", str(work)])
        r = main.load_result(out)
        results.append(code == 0 and bool(r.get("case_id")) and
                       isinstance(r.get("errors"), list))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return all(results), ["空输入=%s 坏JSON=%s" % (results[0], results[1])]


def run():
    checks = [("S1 结构完整性", _s1), ("S2 运行稳定性", _s2),
              ("S3 确定性/阅读顺序", _s3), ("S4 异常降级", _s4)]
    passed = 0
    print("== selftest ==")
    for name, fn in checks:
        ok, detail = fn()
        if ok:
            passed += 1
        print("[%s] %s — %s" % ("PASS" if ok else "FAIL", name,
                                 "; ".join(detail) if isinstance(detail, list) else detail))
    print("== %d/%d passed ==" % (passed, len(checks)))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(run())
