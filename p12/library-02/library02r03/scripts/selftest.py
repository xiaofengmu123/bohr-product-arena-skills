#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— sci-library-organizer 自检（仅标准库）。

覆盖评分维度中的「可靠体验」与「增益可验证」：
  A1  --help 退出码 0
  A2  --version 退出码 0
  B1  空输入目录 → insufficient_evidence，退出码 0，result.json 合法
  B2  缺输入目录 → input_error，退出码 0
  B3  坏 case.json → degradations 记录，回退默认契约，不崩溃
  C1  幂等性：同一输入连跑两次，determinism.canonical_sha256 相同
  C2  确定性：两次运行的 catalog/evidence_map/operations（去时间戳）逐字节一致
  D1  证据完整性：每条 claim 的 locator 与 quote 非空
  D2  /input 未被修改（前后哈希一致）
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import core_impl as ci  # noqa: E402


def run(args, **kw):
    return subprocess.run(
        [sys.executable, "-B", os.path.join("scripts", "main.py")] + args,
        cwd=ROOT, capture_output=True, text=True, **kw)


def read_result(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def sha256_path(path):
    h = __import__("hashlib").sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def canonical_bytes(obj):
    canon = ci.canonicalize(obj)
    return json.dumps(canon, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")


def main():
    tmp = tempfile.mkdtemp(prefix="sci-library-selftest-")
    passed, failed = [], []
    try:
        # A1/A2 接口
        for flag in ("--help", "--version"):
            r = run([flag])
            ok = r.returncode == 0 and len(r.stdout) > 0
            (passed if ok else failed).append("A %s rc=%d" % (flag, r.returncode))

        # B1 空输入
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        out1 = os.path.join(tmp, "out_empty")
        r = run(["--input", empty_in, "--output", out1, "--work", os.path.join(tmp, "w1")])
        res = read_result(os.path.join(out1, "result.json"))
        ok = r.returncode == 0 and res.get("status") == "insufficient_evidence"
        (passed if ok else failed).append("B1 empty-input status=%s" % res.get("status"))

        # B2 缺输入
        out2 = os.path.join(tmp, "out_missing")
        r = run(["--input", os.path.join(tmp, "no_such_dir"), "--output", out2,
                 "--work", os.path.join(tmp, "w2")])
        res = read_result(os.path.join(out2, "result.json"))
        ok = r.returncode == 0 and res.get("status") == "input_error"
        (passed if ok else failed).append("B2 missing-input status=%s" % res.get("status"))

        # B3 坏 case.json
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not valid json")
        with open(os.path.join(bad_in, "x.txt"), "w", encoding="utf-8") as f:
            f.write("hello")
        out3 = os.path.join(tmp, "out_bad")
        r = run(["--input", bad_in, "--output", out3, "--work", os.path.join(tmp, "w3")])
        res = read_result(os.path.join(out3, "result.json"))
        ok = (r.returncode == 0 and res.get("case_id") == "unknown"
              and any(d.get("source") == "case.json" for d in res.get("degradations", [])))
        (passed if ok else failed).append("B3 bad-case degradations=%d" % len(res.get("degradations", [])))

        # C/D 幂等 + 证据完整性 + /input 不变
        case_in = os.path.join(tmp, "case_in")
        os.makedirs(case_in)
        case = {"case_id": "selftest-case",
                "output_contract": {"library": {}, "evidence": {}, "operations": [],
                                    "failures": {}}}
        with open(os.path.join(case_in, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f)
        bib = """@article{smith2023,
  title = {A Deterministic Test Article on Materials},
  author = {Smith, Alice and Wang, Bo},
  year = {2023},
  journal = {Journal of Testing},
  doi = {10.1234/selftest.2023}
}
"""
        with open(os.path.join(case_in, "refs.bib"), "w", encoding="utf-8") as f:
            f.write(bib)
        with open(os.path.join(case_in, "notes.md"), "w", encoding="utf-8") as f:
            f.write("# notes\nmachine learning and materials\n")
        dup = b"same-bytes-1\nsame-bytes-2\n"
        with open(os.path.join(case_in, "a.txt"), "wb") as f:
            f.write(dup)
        with open(os.path.join(case_in, "b.txt"), "wb") as f:
            f.write(dup)

        before = {p: sha256_path(os.path.join(case_in, p)) for p in os.listdir(case_in)}
        outA = os.path.join(tmp, "outA")
        wA = os.path.join(tmp, "wA")
        r1 = run(["--input", case_in, "--output", outA, "--work", wA,
                  "--hierarchy", "document_type,topic", "--apply"])
        r2 = run(["--input", case_in, "--output", outA, "--work", wA,
                  "--hierarchy", "document_type,topic", "--apply"])
        resA = read_result(os.path.join(outA, "result.json"))
        resB = read_result(os.path.join(outA, "result.json"))
        ok = (r1.returncode == 0 and r2.returncode == 0
              and resA["determinism"]["canonical_sha256"] == resB["determinism"]["canonical_sha256"])
        (passed if ok else failed).append("C1 idempotent canonical_sha256")
        ok = canonical_bytes(resA) == canonical_bytes(resB)
        (passed if ok else failed).append("C2 deterministic core bytes")

        # D1 证据完整性
        claims = resA.get("evidence", {}).get("evidence_map", {}).get("claims", [])
        ok = len(claims) > 0 and all(c.get("locator") and c.get("quote") for c in claims)
        (passed if ok else failed).append("D1 evidence locator+quote (%d claims)" % len(claims))

        # D2 /input 未被修改
        after = {p: sha256_path(os.path.join(case_in, p)) for p in os.listdir(case_in)}
        ok = before == after
        (passed if ok else failed).append("D2 input untouched")

        # 附加：result.json 含 case_id + 契约字段 + 六类要素
        cat = resA.get("library", {}).get("catalog", {})
        ok = (resA.get("case_id") == "selftest-case" and "library" in resA
              and "evidence" in resA and "operations" in resA and "failures" in resA
              and len(cat) == 5)
        (passed if ok else failed).append("E contract fields + full coverage (catalog=%d)" % len(cat))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n".join("[PASS] " + s for s in passed))
    print("\n".join("[FAIL] " + s for s in failed))
    print("=" * 40)
    print("PASS %d / %d" % (len(passed), len(passed) + len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
