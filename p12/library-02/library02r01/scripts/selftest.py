#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-library-organizer 自检（仅标准库，退出码 0 表示通过）。

覆盖：--help / 空输入 / 缺输入 / 坏 case.json / 正常输入 / 幂等 / --apply 二次运行 /
evidence 完整性。所有临时文件写入系统临时目录，运行结束删除。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run_py(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          cwd=cwd or HERE, capture_output=True, text=True)


def write_file(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def strip_timestamps(obj):
    if isinstance(obj, dict):
        return {k: strip_timestamps(v) for k, v in obj.items()
                if k not in ("timestamp", "started_at", "duration_seconds",
                             "generated_at", "time")}
    if isinstance(obj, list):
        return [strip_timestamps(v) for v in obj]
    return obj


def main():
    checks = []
    tmp = tempfile.mkdtemp(prefix="sci-lib-selftest-")

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
        print(("PASS" if ok else "FAIL"), "-", name, ("| " + detail) if detail else "")

    try:
        # 1. --help
        r = run_py(["--help"])
        check("--help 退出码 0", r.returncode == 0, f"rc={r.returncode}")

        # 2. 缺输入
        missing = os.path.join(tmp, "missing")
        out_missing = os.path.join(tmp, "out_missing")
        r = run_py(["--input", missing, "--output", out_missing,
                    "--work", os.path.join(tmp, "w_missing")])
        res = load(os.path.join(out_missing, "result.json"))
        check("缺输入 → input_error", res.get("status") == "input_error",
              f"rc={r.returncode} status={res.get('status')}")
        check("缺输入不抛异常", r.returncode == 0)

        # 3. 空输入
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        out_empty = os.path.join(tmp, "out_empty")
        r = run_py(["--input", empty, "--output", out_empty,
                    "--work", os.path.join(tmp, "w_empty")])
        res = load(os.path.join(out_empty, "result.json"))
        check("空输入 → insufficient_evidence", res.get("status") == "insufficient_evidence",
              f"status={res.get('status')}")
        check("空输入退出码 0", r.returncode == 0)

        # 4. 坏 case.json
        bad = os.path.join(tmp, "bad")
        os.makedirs(bad)
        write_file(os.path.join(bad, "case.json"), "{not-valid-json")
        write_file(os.path.join(bad, "a.txt"), "Title of a paper\nDOI 10.1000/xyz123\n")
        out_bad = os.path.join(tmp, "out_bad")
        r = run_py(["--input", bad, "--output", out_bad,
                    "--work", os.path.join(tmp, "w_bad")])
        res = load(os.path.join(out_bad, "result.json"))
        check("坏 case.json 不崩溃", r.returncode == 0)
        check("坏 case.json 记录 degradations",
              any(d.get("source") == "case.json" for d in res.get("degradations", [])))

        # 5. 正常输入
        inp = os.path.join(tmp, "inp")
        os.makedirs(inp)
        write_file(os.path.join(inp, "case.json"),
                   json.dumps({"case_id": "selftest-case", "output_contract":
                               {"library": {}, "evidence": {}, "operations": [],
                                "failures": {}}}))
        write_file(os.path.join(inp, "task.md"), "# 整理这批文件\n")
        write_file(os.path.join(inp, "refs.bib"),
                   "@article{doe2023,\n title={Deep Learning for Material Design},\n"
                   " author={Doe, John and Smith, Jane},\n year={2023},\n"
                   " journal={Nature Materials},\n doi={10.1038/s41563-023-00001},\n}\n")
        write_file(os.path.join(inp, "refs.ris"),
                   "TY  - JOUR\nTI  - A Survey of Bayesian Inference\n"
                   "AU  - Smith, Jane\nPY  - 2022\nJO  - J. Stat.\n"
                   "DO  - 10.1000/abc222\nER  - \n")
        write_file(os.path.join(inp, "notes.md"),
                   "# 材料目录\n- 补充材料\n- supporting information\n")
        write_file(os.path.join(inp, "sub", "data.csv"), "id,value\n1,2\n")
        out = os.path.join(tmp, "out")
        work = os.path.join(tmp, "work")
        r = run_py(["--input", inp, "--output", out, "--work", work,
                    "--hierarchy", "document_type,topic", "--apply"])
        res = load(os.path.join(out, "result.json"))
        check("正常输入退出码 0", r.returncode == 0, f"rc={r.returncode}")
        check("status ∈ 合法值", res.get("status") in
              ("ok", "partial", "insufficient_evidence", "input_error"),
              f"status={res.get('status')}")
        check("case_id 保留", res.get("case_id") == "selftest-case")
        check("契约字段存在", all(k in res for k in
              ("library", "evidence", "operations", "failures")))
        cat = res["library"]["catalog"]
        # 输入目录共 6 个文件：case.json / task.md / refs.bib / refs.ris / notes.md / sub/data.csv
        check("catalog 覆盖全部文件", len(cat) == 6, f"count={len(cat)}")
        evmap = res["evidence"]["evidence_map"]
        claims = evmap["claims"]
        check("claims 非空", len(claims) > 0, f"claims={len(claims)}")
        check("每条 claim locator+quote 非空",
              all(c.get("locator") and c.get("quote") for c in claims))
        check("evidence_map 含 lineage/rules_applied",
              "lineage" in evmap and "rules_applied" in evmap)
        check("library 目录实际生成",
              os.path.isdir(os.path.join(out, "library")))
        check("rollback.json 存在", os.path.isfile(os.path.join(work, "rollback.json")))

        # 6. 幂等（去掉时间戳字段后一致）
        out2 = os.path.join(tmp, "out2")
        work2 = os.path.join(tmp, "work2")
        r2 = run_py(["--input", inp, "--output", out2, "--work", work2,
                     "--hierarchy", "document_type,topic", "--apply"])
        res2 = load(os.path.join(out2, "result.json"))
        c1 = strip_timestamps({k: res[k] for k in
                               ("library", "evidence", "operations")})
        c2 = strip_timestamps({k: res2[k] for k in
                               ("library", "evidence", "operations")})
        check("重跑幂等（catalog/evidence/operations 一致）", c1 == c2)

        # 7. --apply 二次运行（同一 output）
        r3 = run_py(["--input", inp, "--output", out, "--work", work,
                     "--hierarchy", "document_type,topic", "--apply"])
        res3 = load(os.path.join(out, "result.json"))
        already = [o for o in res3["operations"] if o.get("op") == "already_present"]
        check("二次 --apply 不重复复制", len(already) > 0, f"already={len(already)}")
        check("二次 --apply 退出码 0", r3.returncode == 0)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [c for c in checks if not c[1]]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
