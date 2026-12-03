#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py：端到端自检，仅标准库。

在临时目录构造四类输入（空目录 / 坏 JSON / 缺契约 / 正常合成案例），
通过 subprocess 调用 main.py 全链路（discover→skeleton→index→merge→finalize→validate），
验证：合法 JSON、case_id/status、契约回填、证据逐字核验、去重与确定性。
合成案例仅为自检夹具，不是正式测试答案。
退出码：0 = 全部通过；1 = 存在失败。
"""
import json
import os
import subprocess
import sys
import tempfile

MAIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
PASS, FAIL = [], []


def run(args, cwd, timeout=90):
    return subprocess.run([sys.executable, "-B", MAIN] + args, cwd=cwd,
                          capture_output=True, text=True, timeout=timeout)


def check(cond, name, detail=""):
    PASS.append(name) if cond else FAIL.append(name)
    print(("[PASS] " if cond else "[FAIL] ") + name +
          (("  -- " + detail) if detail and not cond else ""))


def mkdirs(base, name):
    root = os.path.join(base, name)
    for d in ("input", "output", "work"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    return root


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def scenario_empty(base):
    """场景 1：空输入目录，退出码 0，产出合法 result.json。"""
    root = mkdirs(base, "empty")
    r1 = run(["discover", "--input", root + "/input", "--work", root + "/work"], root)
    r2 = run(["skeleton", "--input", root + "/input",
              "--output", root + "/output", "--work", root + "/work"], root)
    r3 = run(["validate", "--input", root + "/input",
              "--output", root + "/output", "--work", root + "/work"], root)
    ok = r1.returncode == 0 and r2.returncode == 0 and r3.returncode == 0
    res = read_json(root + "/output/result.json")
    ok = ok and res.get("status") == "insufficient_evidence" \
        and bool(res.get("case_id"))
    check(ok, "empty_input_graceful",
          "rc=%d/%d/%d status=%s" % (r1.returncode, r2.returncode,
                                     r3.returncode, res.get("status")))


def scenario_bad_json(base):
    """场景 2：坏 JSON 的 case.json，降级不崩溃，status=input_error。"""
    root = mkdirs(base, "badjson")
    write(root + "/input/case.json", "{ this is not valid json !")
    r1 = run(["discover", "--input", root + "/input", "--work", root + "/work"], root)
    r2 = run(["skeleton", "--input", root + "/input",
              "--output", root + "/output", "--work", root + "/work"], root)
    res = read_json(root + "/output/result.json")
    ok = r1.returncode == 0 and r2.returncode == 0 \
        and res.get("status") == "input_error" \
        and any("bad_json" in str(e) for e in res.get("errors", []))
    check(ok, "bad_json_graceful",
          "rc=%d/%d status=%s" % (r1.returncode, r2.returncode, res.get("status")))


def scenario_no_contract(base):
    """场景 3：合法 case.json 但无 output_contract，回退标准断言结构。"""
    root = mkdirs(base, "nocontract")
    write(root + "/input/case.json",
          json.dumps({"case_id": "nc-1", "task": "extract assertions"},
                     ensure_ascii=False))
    write(root + "/input/paper.txt",
          "背景。This method achieves 0.91 F1 on the benchmark.\n\n"
          "结果。The improvement is significant.")
    run(["discover", "--input", root + "/input", "--work", root + "/work"], root)
    run(["skeleton", "--input", root + "/input",
         "--output", root + "/output", "--work", root + "/work"], root)
    res = read_json(root + "/output/result.json")
    ok = res.get("case_id") == "nc-1" and "assertions" in res \
        and "evidence_map" in res and "answer_summary" in res \
        and res.get("status") in ("ok", "partial")
    check(ok, "missing_contract_fallback",
          "case_id=%s fields=%s" % (res.get("case_id"), sorted(res.keys())))


def scenario_normal(base):
    """场景 4：正常合成案例，全链路 + 证据核验 + 去重 + 确定性。"""
    root = mkdirs(base, "normal")
    case = {
        "case_id": "norm-1",
        "output_contract": {
            "assertions": "array",
            "answer_summary": "string",
            "key_findings": {"type": "array"},
        },
    }
    write(root + "/input/case.json", json.dumps(case, ensure_ascii=False))
    paper = ("Methods. We evaluated on 1,000 held-out samples.\n\n"
             "Results. The proposed model reaches 0.91 F1 score.\n\n"
             "Conclusion. The gain is significant versus the baseline.")
    write(root + "/input/paper.txt", paper)
    batch = {
        "assertions": [{
            "text": "The proposed model reaches 0.91 F1 score.",
            "subject": "proposed model", "relation_type": "quantitative",
            "object": "0.91 F1", "scope": "held-out samples",
            "polarity": "positive", "modality": "fact",
            "support_level": "fully_supported",
            "evidence": {"quote": "The proposed model reaches 0.91 F1 score.",
                         "locator": "paper.txt#par2",
                         "evidence_type": "direct_quote"},
            "confidence": 0.95, "confidence_basis": "verbatim_quote",
            "source": "S1",
        }],
        "sources": [{"source_id": "S1", "title": "Synthetic Test Paper",
                     "authors": ["Tester"], "year": 2026, "doi": None,
                     "file": "paper.txt", "type": "paper"}],
        "answer_summary": "合成案例：模型达到 0.91 F1。",
    }
    write(root + "/work/batch1.json", json.dumps(batch, ensure_ascii=False))

    for sub in (["discover"], ["skeleton"], ["index"],
                ["merge", "--batch", root + "/work/batch1.json"],
                ["finalize"]):
        r = run(sub + ["--input", root + "/input",
                       "--output", root + "/output", "--work", root + "/work"],
                root)
        if r.returncode != 0:
            check(False, "normal_pipeline_step_" + sub[0],
                  "rc=%d stderr=%s" % (r.returncode, r.stderr[:200]))
            return

    res = read_json(root + "/output/result.json")
    va = run(["validate", "--strict", "--input", root + "/input",
              "--output", root + "/output", "--work", root + "/work"], root)
    a = res.get("assertions") or []
    ev = a[0].get("evidence", {}) if a else {}
    ok = res.get("case_id") == "norm-1" \
        and res.get("status") in ("ok", "partial") \
        and len(a) == 1 and ev.get("verified") is True \
        and "key_findings" in res and res.get("answer_summary") \
        and va.returncode == 0
    check(ok, "normal_full_pipeline",
          "status=%s n=%d verified=%s rc_validate=%d"
          % (res.get("status"), len(a), ev.get("verified"), va.returncode))

    # 去重：再次 merge 同一批，断言数不变
    run(["merge", "--batch", root + "/work/batch1.json",
         "--input", root + "/input", "--output", root + "/output",
         "--work", root + "/work"], root)
    res2 = read_json(root + "/output/result.json")
    check(len(res2.get("assertions") or []) == 1, "merge_dedup",
          "n=%d" % len(res2.get("assertions") or []))

    # 确定性：index 两次语料一致
    run(["index", "--input", root + "/input", "--work", root + "/work"], root)
    c1 = open(root + "/work/evidence_corpus.jsonl", encoding="utf-8").read()
    run(["index", "--input", root + "/input", "--work", root + "/work"], root)
    c2 = open(root + "/work/evidence_corpus.jsonl", encoding="utf-8").read()
    check(c1 == c2, "index_deterministic", "corpus hashes differ")


def main():
    base = tempfile.mkdtemp(prefix="selftest_nanopub_")
    try:
        scenario_empty(base)
        scenario_bad_json(base)
        scenario_no_contract(base)
        scenario_normal(base)
    except Exception as e:  # noqa: BLE001
        import traceback
        check(False, "unexpected_exception", repr(e))
        traceback.print_exc()
    print("\n%s passed, %s failed" % (len(PASS), len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
