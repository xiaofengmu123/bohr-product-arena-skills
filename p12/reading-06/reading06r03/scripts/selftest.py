#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest.py：端到端自检。

覆盖：空输入、坏 JSON、缺输入目录、缺契约默认回填、常规输入、
确定性（同输入两次运行字节一致）、merge 幂等。

退出码：0=全部通过，非 0=存在失败项。
仅依赖 Python 标准库；用 sys.executable 调用同目录 main.py / verify.py。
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
VERIFY = os.path.join(HERE, "verify.py")
_MISSING = object()


def run(argv):
    return subprocess.run([sys.executable, "-B"] + argv, capture_output=True, text=True)


def run_main(input_dir, output_dir, work_dir, merge=None):
    cmd = [MAIN, "--input", input_dir, "--output", output_dir, "--work", work_dir]
    if merge:
        cmd += ["--merge", merge]
    return run(cmd)


def make_case(root, case_text=_MISSING, extra_files=None):
    input_dir = os.path.join(root, "input")
    os.makedirs(input_dir, exist_ok=True)
    if case_text is not _MISSING:
        with open(os.path.join(input_dir, "case.json"), "w", encoding="utf-8") as f:
            f.write(case_text)
    for rel, content in (extra_files or {}).items():
        p = os.path.join(input_dir, rel.replace("/", os.sep))
        d = os.path.dirname(p)
        if d:
            os.makedirs(d, exist_ok=True)
        if isinstance(content, bytes):
            with open(p, "wb") as f:
                f.write(content)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
    return input_dir


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


NORMAL_CASE = json.dumps({
    "case_id": "case-normal-001",
    "output_contract": {"answer": None, "params_table": [], "attribution": []},
})
NORMAL_EXTRAS = {
    "task.md": "# 任务\n运行两种候选数值方法并比较指标。\n",
    "materials/paper_note.md": "# 方法\n学习率 lr=0.01，随机种子 seed=42。\n",
    "materials/method_a.py": "def run():\n    return 0.91\n",
    "materials/method_b.py": "def run():\n    return 0.87\n",
    "materials/fake.pdf": b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n",
}


def main():
    results = []
    tmp = tempfile.mkdtemp(prefix="sci-repro-selftest-")

    def check(name, fn):
        try:
            fn()
            print(f"PASS {name}")
            results.append(True)
        except AssertionError as e:
            print(f"FAIL {name}: {e}")
            results.append(False)
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            results.append(False)

    try:
        def t_empty():
            d = os.path.join(tmp, "empty")
            inp = make_case(d)
            out, work = os.path.join(d, "output"), os.path.join(d, "work")
            r = run_main(inp, out, work)
            assert r.returncode == 0, r.stderr
            rj = read_json(os.path.join(out, "result.json"))
            assert rj["status"] == "insufficient_evidence", rj["status"]
            assert isinstance(rj["case_id"], str)
            assert run([VERIFY, "--input", inp, "--output", out]).returncode == 0
        check("empty_input", t_empty)

        def t_badjson():
            d = os.path.join(tmp, "badjson")
            inp = make_case(d, case_text="{ not json !!", extra_files={"paper.md": "# t\nx"})
            out, work = os.path.join(d, "output"), os.path.join(d, "work")
            r = run_main(inp, out, work)
            assert r.returncode == 0, r.stderr
            rj = read_json(os.path.join(out, "result.json"))
            assert rj["status"] == "input_error", rj["status"]
            assert any("bad_case_json" in e for e in rj.get("errors", []))
            assert "answer" in rj
        check("bad_json", t_badjson)

        def t_missing_dir():
            d = os.path.join(tmp, "missingdir")
            out, work = os.path.join(d, "output"), os.path.join(d, "work")
            r = run_main(os.path.join(d, "no-such-input"), out, work)
            assert r.returncode == 0, r.stderr
            rj = read_json(os.path.join(out, "result.json"))
            assert rj["status"] == "insufficient_evidence", rj["status"]
        check("missing_input_dir", t_missing_dir)

        def t_nocontract():
            d = os.path.join(tmp, "nocontract")
            inp = make_case(d, case_text=json.dumps({"case_id": "case-x"}),
                            extra_files={"a.txt": "x"})
            out, work = os.path.join(d, "output"), os.path.join(d, "work")
            assert run_main(inp, out, work).returncode == 0
            rj = read_json(os.path.join(out, "result.json"))
            assert rj.get("answer") is None
            assert "answer" in rj
        check("default_contract", t_nocontract)

        def t_normal():
            d = os.path.join(tmp, "normal")
            inp = make_case(d, case_text=NORMAL_CASE, extra_files=NORMAL_EXTRAS)
            out, work = os.path.join(d, "output"), os.path.join(d, "work")
            r = run_main(inp, out, work)
            assert r.returncode == 0, r.stderr
            rj = read_json(os.path.join(out, "result.json"))
            assert rj["case_id"] == "case-normal-001"
            assert rj["status"] == "partial"
            for k in ("answer", "params_table", "attribution"):
                assert k in rj, k
            assert rj["params_table"] == [] and rj["attribution"] == []
            assert os.path.isfile(os.path.join(out, "materials.csv"))
            assert run([VERIFY, "--input", inp, "--output", out]).returncode == 0
        check("normal_input", t_normal)

        def t_determinism():
            d = os.path.join(tmp, "det")
            inp = make_case(d, case_text=NORMAL_CASE, extra_files=NORMAL_EXTRAS)
            outs = []
            for i in (1, 2):
                out, work = os.path.join(d, f"output{i}"), os.path.join(d, f"work{i}")
                assert run_main(inp, out, work).returncode == 0
                outs.append(out)
            for name in ("result.json", "report.md", "materials.csv"):
                assert read_bytes(os.path.join(outs[0], name)) == \
                    read_bytes(os.path.join(outs[1], name)), f"{name} 两次运行不一致"
        check("determinism", t_determinism)

        def t_merge_idempotent():
            d = os.path.join(tmp, "merge")
            inp = make_case(d, case_text=NORMAL_CASE, extra_files=NORMAL_EXTRAS)
            out, work = os.path.join(d, "output"), os.path.join(d, "work")
            assert run_main(inp, out, work).returncode == 0
            patch = {
                "status": "ok",
                "answer": {"reproduction": "reproduced", "metric": 0.91},
                "sources": [{"locator": "materials/paper_note.md#L2",
                             "quote": "学习率 lr=0.01，随机种子 seed=42。"}],
                "uncertainty": {"low_confidence": ["lr 单位未注明"]},
            }
            pp = os.path.join(work, "patch.json")
            with open(pp, "w", encoding="utf-8") as f:
                json.dump(patch, f, ensure_ascii=False)
            assert run_main(inp, out, work, merge=pp).returncode == 0
            first = read_bytes(os.path.join(out, "result.json"))
            assert run_main(inp, out, work, merge=pp).returncode == 0
            second = read_bytes(os.path.join(out, "result.json"))
            assert first == second, "merge 非幂等"
            rj = read_json(os.path.join(out, "result.json"))
            assert rj["status"] == "ok"
            assert rj["answer"]["metric"] == 0.91
            assert rj["sources"][0]["locator"].startswith("materials/")
            assert run([VERIFY, "--input", inp, "--output", out]).returncode == 0
        check("merge_idempotent", t_merge_idempotent)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = all(results)
    print(f"\nselftest {'PASS' if ok else 'FAIL'}: {sum(results)}/{len(results)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
