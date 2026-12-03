#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检脚本：在临时目录构造 4 类场景，验证脚手架全链路与降级行为。

场景：
  s1_empty          空输入目录        → status=insufficient_evidence，退出码 0
  s2_bad_json       case.json 坏 JSON  → 有合法降级产物，退出码 0
  s3_no_contract    无 output_contract → 回退 canonical 三字段，退出码 0
  s4_full           有契约 + 材料 + 中间产物 → assemble/validate 通过，退出码 0
另做一次重复运行一致性检查（同输入两次 assemble 逐字节一致）。

只用标准库；main.py 与本文件同目录。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args, cwd):
    proc = subprocess.run([sys.executable, "-B", MAIN] + args,
                          cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=180)
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), \
        proc.stderr.decode("utf-8", "replace")


def read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def make_tree(root, files):
    for rel, content in files.items():
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)


def check(name, cond, detail=""):
    print("  [%s] %s %s" % ("PASS" if cond else "FAIL", name, detail))
    return bool(cond)


def s1_empty():
    root = tempfile.mkdtemp(prefix="selftest_empty_")
    inp, out, work = (os.path.join(root, "input"), os.path.join(root, "output"),
                      os.path.join(root, "work"))
    os.makedirs(inp)
    code, _so, se = run(["run", "--input", inp, "--output", out, "--work", work], root)
    res = read_json(os.path.join(out, "result.json"))
    ok = code == 0 and res.get("status") == "insufficient_evidence"
    shutil.rmtree(root, ignore_errors=True)
    return check("s1_empty", ok, "status=%s code=%d" % (res.get("status"), code))


def s2_bad_json():
    root = tempfile.mkdtemp(prefix="selftest_badjson_")
    inp, out, work = (os.path.join(root, "input"), os.path.join(root, "output"),
                      os.path.join(root, "work"))
    make_tree(root, {"input/case.json": '{"case_id": "x", broken',
                     "input/task.md": "# task\n"})
    code, _so, _se = run(["run", "--input", inp, "--output", out, "--work", work], root)
    res = read_json(os.path.join(out, "result.json"))
    ok = code == 0 and res.get("status") in ("input_error", "partial") \
        and res.get("errors")
    shutil.rmtree(root, ignore_errors=True)
    return check("s2_bad_json", ok, "status=%s code=%d" % (res.get("status"), code))


def s3_no_contract():
    root = tempfile.mkdtemp(prefix="selftest_nocontract_")
    inp, out, work = (os.path.join(root, "input"), os.path.join(root, "output"),
                      os.path.join(root, "work"))
    paper = "Title: Demo Paper\n\nAbstract paragraph one.\n\n" \
            "Results: The method improves accuracy by 3 points.\n"
    make_tree(root, {"input/case.json": '{"case_id": "c3"}',
                     "input/task.md": "# task\n",
                     "input/paper.md": paper})
    code, _so, _se = run(["run", "--input", inp, "--output", out, "--work", work], root)
    res = read_json(os.path.join(out, "result.json"))
    ok = code == 0 and "assertions" in res and "evidence_map" in res \
        and "answer_summary" in res and res.get("status") == "partial"
    shutil.rmtree(root, ignore_errors=True)
    return check("s3_no_contract", ok, "status=%s code=%d" % (res.get("status"), code))


def s4_full():
    root = tempfile.mkdtemp(prefix="selftest_full_")
    inp, out, work = (os.path.join(root, "input"), os.path.join(root, "output"),
                      os.path.join(root, "work"))
    paper = "Title: Demo Paper\n\n" \
            "We report that the model reaches 92.1% accuracy.\n\n" \
            "The control group reaches 88.0%.\n"
    case = {
        "case_id": "c4",
        "output_contract": {"findings": {"type": "array"},
                            "summary": {"type": "string"}},
    }
    assertions = [{
        "assertion_id": "A0001",
        "text": "The model reaches 92.1% accuracy.",
        "subject": {"name": "the model", "type": "method"},
        "predicate": {"relation_type": "measures", "polarity": "positive"},
        "object": {"name": "92.1% accuracy", "type": "metric"},
        "scope": {"conditions": [], "quantifiers": []},
        "evidence": {"quote": "the model reaches 92.1% accuracy.",
                     "locator": "paper.md#p1.par2",
                     "evidence_type": "direct"},
        "support_level": "direct",
        "confidence": "high",
        "source": "S1",
    }]
    sources = [{"source_id": "S1", "title": "Demo Paper", "year": 2026,
                "authors": [], "doi": None, "version": None}]
    answer = {"findings": assertions, "summary": "The model reaches 92.1%.",
              "status": "ok"}
    make_tree(root, {
        "input/case.json": json.dumps(case),
        "input/task.md": "# task\n",
        "input/paper.md": paper,
        "work/assertions/batch01.jsonl":
            "\n".join(json.dumps(a) for a in assertions) + "\n",
        "work/sources.json": json.dumps(sources),
        "work/answer.json": json.dumps(answer),
    })
    code, _so, _se = run(["run", "--input", inp, "--output", out, "--work", work], root)
    res = read_json(os.path.join(out, "result.json"))
    ok = code == 0 and res.get("status") == "ok" and res.get("findings") \
        and res["findings"][0]["assertion_id"] == "A0001"
    # 重复运行一致性：再 assemble 一次，逐字节比较
    run(["assemble", "--input", inp, "--output", out, "--work", work], root)
    with open(os.path.join(out, "result.json"), "rb") as fh:
        bytes1 = fh.read()
    run(["assemble", "--input", inp, "--output", out, "--work", work], root)
    with open(os.path.join(out, "result.json"), "rb") as fh:
        bytes2 = fh.read()
    determin = bytes1 == bytes2
    shutil.rmtree(root, ignore_errors=True)
    return check("s4_full", ok and determin,
                 "status=%s code=%d deterministic=%s" % (res.get("status"), code, determin))


def main():
    print("selftest start (main.py %s)" % MAIN)
    results = [s1_empty(), s2_bad_json(), s3_no_contract(), s4_full()]
    passed = sum(1 for r in results if r)
    print("selftest: %d/%d passed" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
