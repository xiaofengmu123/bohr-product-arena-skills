#!/usr/bin/env python3
"""selftest.py — sci-library-organizer 自检（仅标准库）。

覆盖：--help / 空输入 / 缺输入 / 坏 JSON / 幂等 / 证据完整性。
退出码 0 表示全部通过；非 0 表示至少一项失败。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
PY = [sys.executable, "-B", MAIN]


def run_main(args, timeout=120):
    # 以字节捕获输出，避免 Windows 控制台 GBK 编码导致的解码失败；自检只看 returncode 与落盘 JSON。
    return subprocess.run(PY + args, capture_output=True, timeout=timeout)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def make_input(root, files, case_json=None):
    os.makedirs(root, exist_ok=True)
    for rel, content in files.items():
        p = os.path.join(root, rel)
        if os.path.dirname(rel):
            os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        kw = {"encoding": "utf-8"} if mode == "w" else {}
        with open(p, mode, **kw) as f:
            f.write(content)
    if case_json is not None:
        with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case_json, f, ensure_ascii=False)


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  ({detail})" if detail else ""))
    return cond


def main():
    failures = 0
    tmp = tempfile.mkdtemp(prefix="selftest-")

    # 1) --help
    r = run_main(["--help"])
    failures += 0 if check("--help exits 0", r.returncode == 0, f"rc={r.returncode}") else 1

    # 2) 空输入 -> insufficient_evidence
    empty_in = os.path.join(tmp, "empty_in")
    empty_out = os.path.join(tmp, "empty_out")
    empty_work = os.path.join(tmp, "empty_work")
    os.makedirs(empty_in, exist_ok=True)
    r = run_main(["--input", empty_in, "--output", empty_out, "--work", empty_work])
    ok = r.returncode == 0 and os.path.isfile(os.path.join(empty_out, "result.json"))
    status = load_json(os.path.join(empty_out, "result.json"))["status"] if ok else None
    failures += 0 if check("empty input -> insufficient_evidence",
                           ok and status == "insufficient_evidence", f"rc={r.returncode} status={status}") else 1

    # 3) 缺输入 -> input_error
    miss_in = os.path.join(tmp, "does_not_exist")
    miss_out = os.path.join(tmp, "miss_out")
    miss_work = os.path.join(tmp, "miss_work")
    r = run_main(["--input", miss_in, "--output", miss_out, "--work", miss_work])
    ok = r.returncode == 0 and os.path.isfile(os.path.join(miss_out, "result.json"))
    status = load_json(os.path.join(miss_out, "result.json"))["status"] if ok else None
    failures += 0 if check("missing input -> input_error",
                           ok and status == "input_error", f"rc={r.returncode} status={status}") else 1

    # 4) 坏 case.json -> degradations + 默认契约回退
    bad_in = os.path.join(tmp, "bad_in")
    make_input(bad_in, {"notes.txt": "hello"})
    # 用坏字节写 case.json（覆盖合法 JSON，验证降级路径）
    with open(os.path.join(bad_in, "case.json"), "wb") as f:
        f.write(b"{ not valid json")
    bad_out = os.path.join(tmp, "bad_out")
    bad_work = os.path.join(tmp, "bad_work")
    r = run_main(["--input", bad_in, "--output", bad_out, "--work", bad_work])
    ok = r.returncode == 0 and os.path.isfile(os.path.join(bad_out, "result.json"))
    deg = load_json(os.path.join(bad_out, "result.json")).get("degradations", []) if ok else []
    failures += 0 if check("bad JSON -> degradations, no crash",
                           ok and any("case.json" in str(d.get("source")) for d in deg), f"rc={r.returncode}") else 1

    # 5) 正常样例 + 幂等 + 证据完整性
    good_in = os.path.join(tmp, "good_in")
    bib = ("@article{smith2023,\n  title={Deep Learning for Materials},\n"
           "  author={Smith, John and Li, Mei},\n  year={2023},\n"
           "  journal={Nature Materials},\n  doi={10.1038/s41563-023-01234}\n}")
    files = {
        "paper.pdf": b"%PDF-1.4 fake",  # 无文本层占位
        "paper_copy.pdf": b"%PDF-1.4 fake",
        "refs.bib": bib,
        "data.csv": "x,y\n1,2\n",
        "notes/readme.md": "# readme notes\n",
    }
    make_input(good_in, files, case_json={
        "case_id": "selftest-case",
        "output_contract": {"library": {}, "evidence": {}, "operations": [], "failures": {}},
    })
    good_out = os.path.join(tmp, "good_out")
    good_work = os.path.join(tmp, "good_work")
    decisions = {
        "hierarchy": ["document_type", "year"],
        "files": {
            "paper.pdf": {
                "document_type": "journal_article",
                "metadata": {"title": "Deep Learning for Materials", "authors": ["Smith, John", "Li, Mei"],
                             "year": "2023", "journal": "Nature Materials",
                             "doi": "10.1038/s41563-023-01234"},
                "quote": "@article{smith2023,", "locator": "refs.bib#title", "confidence": "high",
            }
        },
    }
    dpath = os.path.join(tmp, "decisions.json")
    with open(dpath, "w", encoding="utf-8") as f:
        json.dump(decisions, f, ensure_ascii=False)

    r1 = run_main(["--input", good_in, "--output", good_out, "--work", good_work,
                   "--decisions", dpath, "--hierarchy", "document_type,year", "--apply"])
    ok1 = r1.returncode == 0 and os.path.isfile(os.path.join(good_out, "result.json"))
    res1 = load_json(os.path.join(good_out, "result.json")) if ok1 else None
    failures += 0 if check("normal run produces result.json", ok1, f"rc={r1.returncode}") else 1

    good_out2 = os.path.join(tmp, "good_out2")
    good_work2 = os.path.join(tmp, "good_work2")
    r2 = run_main(["--input", good_in, "--output", good_out2, "--work", good_work2,
                   "--decisions", dpath, "--hierarchy", "document_type,year", "--apply"])
    res2 = load_json(os.path.join(good_out2, "result.json")) if r2.returncode == 0 else None
    same = res1 is not None and res2 is not None and (
        res1["library"]["catalog"] == res2["library"]["catalog"]
        and res1["library"]["evidence_map"]["claims"] == res2["library"]["evidence_map"]["claims"]
        and res1["operations"] == res2["operations"]
    )
    failures += 0 if check("idempotent catalog/claims/operations", same, "excluding timestamps") else 1

    if res1 is not None:
        claims = res1["library"]["evidence_map"]["claims"]
        complete = bool(claims) and all(
            c.get("locator") and c.get("quote") for c in claims)
        failures += 0 if check("every claim has locator + quote",
                               complete, f"{len(claims)} claims") else 1
        contract_ok = all(k in res1 for k in ("case_id", "library", "evidence",
                                              "operations", "failures", "status", "sources",
                                              "uncertainty", "limitations", "pending_human", "change_log"))
        failures += 0 if check("result.json has full contract + extras", contract_ok) else 1
        # 幂等：--apply 再次运行不重复复制
        r3 = run_main(["--input", good_in, "--output", good_out, "--work", good_work,
                       "--decisions", dpath, "--hierarchy", "document_type,year", "--apply"])
        res3 = load_json(os.path.join(good_out, "result.json")) if r3.returncode == 0 else None
        if res3 is not None:
            already = sum(1 for op in res3["operations"] if op["disposition"] == "already_present")
            failures += 0 if check("re-apply marks already_present (no overwrite)", already > 0,
                                   f"already_present={already}") else 1

    print(f"\nselftest finished: {'ALL PASS' if failures == 0 else str(failures) + ' FAILURE(S)'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
