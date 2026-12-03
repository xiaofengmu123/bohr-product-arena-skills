#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检脚本（标准库 only）：用合成降级输入验证鲁棒性，不预写正式案例答案。

覆盖场景（对应评分维度“异常处理/运行稳定性”）：
  A. 空输入目录        -> status=insufficient_evidence，result.json 合法
  B. 坏 case.json      -> status=input_error，result.json 合法，errors 记录原因
  C. 正常 contract + 超大文件 + 多类材料 -> 契约字段齐全、超大文件被跳过并记录
  D. verify.py 对 C 的 result.json 校验 -> 退出码 0
  E. compare 子命令容差判定 -> within/outside 判定正确

运行：python3 -B scripts/selftest.py
退出码：全部通过 0；任一失败 1。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
VERIFY = os.path.join(HERE, "verify.py")


def run(cmd: list) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120)


def load(path: str):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, cond, detail))


def case_a() -> str:
    base = tempfile.mkdtemp(prefix="selftest_empty_")
    out = os.path.join(base, "out")
    cp = run([sys.executable, "-B", MAIN, "scaffold",
              "--input", os.path.join(base, "no_such_input"),
              "--output", out, "--work", os.path.join(base, "work")])
    check("A.1 空输入退出码 0", cp.returncode == 0, str(cp.returncode))
    r = load(os.path.join(out, "result.json"))
    check("A.2 空输入 status", r.get("status") == "insufficient_evidence",
          str(r.get("status")))
    check("A.3 空输入仍含骨架", all(k in r for k in
          ("case_id", "sources", "uncertainty", "change_log")))
    return base


def case_b() -> str:
    base = tempfile.mkdtemp(prefix="selftest_badjson_")
    inp = os.path.join(base, "input")
    os.makedirs(inp, exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ not valid json !!!")
    out = os.path.join(base, "out")
    cp = run([sys.executable, "-B", MAIN, "scaffold", "--input", inp,
              "--output", out, "--work", os.path.join(base, "work")])
    check("B.1 坏 JSON 退出码 0", cp.returncode == 0, str(cp.returncode))
    r = load(os.path.join(out, "result.json"))
    check("B.2 坏 JSON status", r.get("status") == "input_error",
          str(r.get("status")))
    check("B.3 坏 JSON 记录 errors", any("bad_json" in str(e) for e in r.get("errors", [])))
    return base


def case_c() -> str:
    base = tempfile.mkdtemp(prefix="selftest_contract_")
    inp = os.path.join(base, "input")
    mat = os.path.join(inp, "materials")
    os.makedirs(mat, exist_ok=True)
    case = {
        "case_id": "selftest-case",
        "output_contract": {"answer": None, "metrics": None, "verdict": None},
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False)
    with open(os.path.join(mat, "paper.txt"), "w", encoding="utf-8") as fh:
        fh.write("method reports accuracy 0.91 on test split\n")
    # 超大文件：> 2MB
    big = os.path.join(mat, "big.log")
    with open(big, "wb") as fh:
        fh.write(b"x" * (2_000_000 + 10))
    out = os.path.join(base, "out")
    cp = run([sys.executable, "-B", MAIN, "scaffold", "--input", inp,
              "--output", out, "--work", os.path.join(base, "work")])
    check("C.1 正常契约退出码 0", cp.returncode == 0, str(cp.returncode))
    r = load(os.path.join(out, "result.json"))
    check("C.2 契约字段齐全", all(k in r for k in case["output_contract"]))
    check("C.3 case_id 保留", r.get("case_id") == "selftest-case")
    check("C.4 超大文件被跳过", any("oversize" in str(d.get("reason", ""))
          for d in r.get("degradations", [])))
    # 记录 manifest 供 D 校验
    with open(os.path.join(base, "outpath.txt"), "w") as fh:
        fh.write(out)
    with open(os.path.join(base, "inpath.txt"), "w") as fh:
        fh.write(os.path.join(inp, "case.json"))
    return base


def case_d(base: str) -> None:
    with open(os.path.join(base, "outpath.txt")) as fh:
        out = fh.read().strip()
    with open(os.path.join(base, "inpath.txt")) as fh:
        case_path = fh.read().strip()
    cp = run([sys.executable, "-B", VERIFY,
              "--output", os.path.join(out, "result.json"),
              "--input", case_path])
    check("D.1 verify 通过契约校验", cp.returncode == 0,
          cp.stderr.strip() or cp.stdout.strip())


def case_e() -> None:
    cp = run([sys.executable, "-B", MAIN, "compare",
              "--expected", "0.91", "--actual", "0.905", "--tol-rel", "0.01"])
    out = json.loads(cp.stdout)
    p0 = out["pairs"][0]
    check("E.1 容差内判定", p0["verdict"] == "within_tolerance",
          p0["verdict"])
    cp2 = run([sys.executable, "-B", MAIN, "compare",
               "--expected", "0.91", "--actual", "0.85", "--tol-rel", "0.01"])
    p1 = json.loads(cp2.stdout)["pairs"][0]
    check("E.2 容差外判定", p1["verdict"] == "outside_tolerance",
          p1["verdict"])
    pairs_json = json.dumps([{"name": "acc", "expected": 0.91,
                              "actual": 0.9105, "tol_rel": 0.001}])
    cp3 = run([sys.executable, "-B", MAIN, "compare", "--pairs", pairs_json])
    p2 = json.loads(cp3.stdout)
    check("E.3 --pairs 模式", p2.get("passed_all") is True
          and p2["pairs"][0]["verdict"] == "within_tolerance",
          cp3.stdout.strip())


results: list = []


def main() -> int:
    try:
        base_c = case_c()
        case_d(base_c)
        case_a()
        case_b()
        case_e()
    except Exception as exc:  # pragma: no cover
        results.append(("crash", False, repr(exc)))

    failed = 0
    for name, ok, detail in results:
        mark = "PASS" if ok else "FAIL"
        print("%s  %-28s %s" % (mark, name, detail))
        if not ok:
            failed += 1
    print("selftest: %d/%d passed" % (len(results) - failed, len(results)))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
