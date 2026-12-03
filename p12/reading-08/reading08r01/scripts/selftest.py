#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""包级自检：在临时目录跑通 discover→skeleton→index→lookup→validate，并覆盖降级场景。

仅依赖标准库。用法：
    python3 -B scripts/selftest.py            # 输出 PASS/FAIL 摘要，全过退出码 0
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable
FAILURES = []


def run(args):
    return subprocess.run([PY, "-B", MAIN] + args, capture_output=True, text=True)


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (tag, name, detail))
    if not cond:
        FAILURES.append(name)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def write_bytes(path, data):
    with open(path, "wb") as f:
        f.write(data)


def make_case(input_dir):
    os.makedirs(os.path.join(input_dir, "materials"), exist_ok=True)
    write(os.path.join(input_dir, "case.json"), json.dumps({
        "case_id": "selftest-case-01",
        "task": {"output_contract": {
            "answer": "string",
            "key_findings": {"type": "array"},
            "structured": {"type": "object"},
        }},
    }, ensure_ascii=False))
    write(os.path.join(input_dir, "task.md"), "# 测试题面\n\n请拆解断言并绑定证据。\n")
    write(os.path.join(input_dir, "materials", "paper.md"),
          "Title: Deterministic Test Paper\n\n"
          "Abstract: This study shows that drug X inhibits kinase Y. "
          "It also reports a binding affinity of 4.2 nM.\n\n"
          "Results: In vitro, compound X reduced activity of Y by 60%.\n")
    write(os.path.join(input_dir, "materials", "notes.txt"),
          "Supplementary note: the assay used three replicates.\n")
    write_bytes(os.path.join(input_dir, "materials", "scan.pdf"),
                b"%PDF-1.4\n%% no text layer\n")


def make_assertion_result(input_dir, out):
    res = read_json(os.path.join(out, "result.json"))
    res["status"] = "ok"
    res["answer_summary"] = "drug X inhibits kinase Y"
    res["answer"] = "drug X inhibits kinase Y"
    # 断言内联 evidence：quote 逐字；脚本负责去重、编号、哈希、偏移回填与反向链接
    res["assertions"] = [{
        "text": "drug X inhibits kinase Y",
        "subject": "drug X", "subject_type": "compound",
        "predicate": "inhibits", "relation_type": "inhibits",
        "object": "kinase Y", "object_type": "protein",
        "scope": ["in vitro"], "polarity": "positive",
        "evidence": [{
            "quote": "drug X inhibits kinase Y",
            "evidence_type": "direct_quote", "support_role": "primary",
            "minimal_sufficient": True, "minimality_note": "单句足以支撑",
        }],
        "support_level": "direct",
        "confidence": 0.9, "confidence_basis": "verbatim in abstract",
        "source_ids": None, "qa_flags": [],
    }]
    res["evidence_map"] = []
    res["sources"] = [{
        "file": "materials/paper.md", "title": "Deterministic Test Paper",
        "authors": None, "year": None, "doi": None, "venue": None, "version": None,
    }]
    write(os.path.join(out, "result.json"), json.dumps(res, ensure_ascii=False, indent=2))


def test_happy_path():
    root = tempfile.mkdtemp(prefix="np-selftest-")
    input_dir = os.path.join(root, "input")
    work = os.path.join(root, "work")
    out = os.path.join(root, "output")
    for d in (input_dir, work, out):
        os.makedirs(d, exist_ok=True)
    try:
        make_case(input_dir)

        r = run(["discover", "--input", input_dir, "--work", work])
        check("discover exit 0", r.returncode == 0, r.stderr[:120])
        m = read_json(os.path.join(work, "input_manifest.json"))
        check("manifest finds 3 materials", len(m["materials"]) == 3,
              "materials=%d" % len(m["materials"]))

        r = run(["skeleton", "--input", input_dir, "--output", out, "--work", work])
        check("skeleton exit 0", r.returncode == 0, r.stderr[:120])
        res = read_json(os.path.join(out, "result.json"))
        check("skeleton case_id", res.get("case_id") == "selftest-case-01")
        check("skeleton status partial", res.get("status") == "partial")
        check("skeleton contract fields", all(k in res for k in ("answer", "key_findings", "structured")))
        check("skeleton standard fields", all(k in res for k in ("assertions", "evidence_map", "sources", "change_log")))

        r = run(["index", "--input", input_dir, "--work", work])
        check("index exit 0", r.returncode == 0, r.stderr[:120])
        idx = read_json(os.path.join(work, "file_index.json"))
        check("index span count >= 2", idx["span_count"] >= 2, "spans=%d" % idx["span_count"])
        srcs = read_json(os.path.join(work, "sources.json"))
        check("index 3 sources", len(srcs) == 3, "sources=%d" % len(srcs))
        check("scan.pdf no-text flagged",
              any(s["file"].endswith("scan.pdf") and str(s.get("extraction", "")).startswith("failed") for s in srcs))

        r = run(["lookup", "--input", input_dir, "--work", work, "--query", "drug X inhibits kinase Y"])
        check("lookup exit 0", r.returncode == 0, r.stderr[:120])
        hits = json.loads(r.stdout)
        check("lookup finds quote", len(hits) >= 1 and "par" in hits[0]["locator"])

        # 注入一条真实断言（内联 evidence），validate --fix 应回填并建立证据链
        make_assertion_result(input_dir, out)
        r = run(["validate", "--input", input_dir, "--output", out, "--work", work, "--fix"])
        check("validate --fix exit 0", r.returncode == 0,
              r.stdout[-160:] + r.stderr[:120])
        res2 = read_json(os.path.join(out, "result.json"))
        a0 = res2["assertions"][0]
        em = res2["evidence_map"]
        check("assertion_id backfilled", a0.get("assertion_id", "").startswith("A-"))
        check("evidence_map normalized", isinstance(em, list) and len(em) == 1)
        e0 = em[0]
        check("evidence_id backfilled", e0.get("evidence_id", "").startswith("E-"))
        check("evidence locator backfilled", bool(e0.get("locator")))
        check("evidence offsets backfilled", isinstance(e0.get("char_offsets"), list) and len(e0["char_offsets"]) == 2)
        check("evidence quote_sha256 backfilled", isinstance(e0.get("quote_sha256"), str) and len(e0["quote_sha256"]) == 64)
        check("source_id backfilled", e0.get("source_id", "").startswith("S-"))
        check("evidence->assertion backref", a0.get("assertion_id") in e0.get("assertion_ids", []))
        check("assertion evidence_ids linked", len(a0.get("evidence_ids") or []) == 1)

        # 确定性：同一条断言再跑一次应得到相同 assertion_id
        aid1 = a0["assertion_id"]
        run(["validate", "--input", input_dir, "--output", out, "--work", work, "--fix"])
        res3 = read_json(os.path.join(out, "result.json"))
        check("deterministic assertion_id", res3["assertions"][0]["assertion_id"] == aid1)
        return root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_degraded():
    # 空输入目录
    root = tempfile.mkdtemp(prefix="np-selftest-empty-")
    input_dir = os.path.join(root, "input")
    work = os.path.join(root, "work")
    out = os.path.join(root, "output")
    for d in (input_dir, work, out):
        os.makedirs(d, exist_ok=True)
    try:
        r = run(["discover", "--input", input_dir, "--work", work])
        check("empty discover exit 0", r.returncode == 0)
        r = run(["skeleton", "--input", input_dir, "--output", out, "--work", work])
        check("empty skeleton exit 0", r.returncode == 0, r.stderr[:120])
        res = read_json(os.path.join(out, "result.json"))
        check("empty skeleton valid json", isinstance(res, dict) and "status" in res)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # 坏 JSON
    root = tempfile.mkdtemp(prefix="np-selftest-badjson-")
    input_dir = os.path.join(root, "input")
    work = os.path.join(root, "work")
    out = os.path.join(root, "output")
    for d in (input_dir, work, out):
        os.makedirs(d, exist_ok=True)
    try:
        write(os.path.join(input_dir, "case.json"), "{ not valid json")
        r = run(["skeleton", "--input", input_dir, "--output", out, "--work", work])
        check("badjson skeleton exit 0", r.returncode == 0, r.stderr[:120])
        res = read_json(os.path.join(out, "result.json"))
        check("badjson fallback valid", isinstance(res, dict) and res.get("status") in ("partial", "input_error"))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # 缺 output_contract
    root = tempfile.mkdtemp(prefix="np-selftest-nocontract-")
    input_dir = os.path.join(root, "input")
    work = os.path.join(root, "work")
    out = os.path.join(root, "output")
    for d in (input_dir, work, out):
        os.makedirs(d, exist_ok=True)
    try:
        write(os.path.join(input_dir, "case.json"), json.dumps({"case_id": "no-contract"}, ensure_ascii=False))
        r = run(["skeleton", "--input", input_dir, "--output", out, "--work", work])
        check("nocontract skeleton exit 0", r.returncode == 0)
        res = read_json(os.path.join(out, "result.json"))
        check("nocontract fallback fields", "assertions" in res and "evidence_map" in res)
        check("nocontract degradation noted",
              any(d.get("reason") == "output_contract_missing" for d in res.get("degradations", [])))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    print("== selftest: happy path ==")
    test_happy_path()
    print("== selftest: degraded ==")
    test_degraded()
    print("")
    if FAILURES:
        print("FAILED: %d check(s): %s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
