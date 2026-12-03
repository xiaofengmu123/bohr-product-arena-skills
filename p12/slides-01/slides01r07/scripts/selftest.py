#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检脚本（纯标准库，退出码 0 才算通过）。

在临时目录内复现「鲁棒性变体」的关键场景，不依赖 /input、/app：
  1. --help 可运行、退出码 0；
  2. 空输入目录 → 写 insufficient_evidence 的 result.json，不崩溃；
  3. 坏 JSON → 写 input_error/partial 的 result.json，不崩溃；
  4. 缺输入目录 → 写 result.json，不崩溃；
  5. scaffold + build-pptx（含模板继承路径与无模板兜底路径）产物可打开；
  6. validate 能识别缺证据、缺逐字 quote；
  7. 同一输入两次 build 结果字节一致（确定性）。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import core_impl as core

ROOT = Path(__file__).resolve().parent
MAIN = ROOT / "main.py"

CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append((name, bool(ok), detail))


def run(args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(MAIN), *args],
        cwd=str(cwd or ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace")


def sample_draft(n=3):
    return {"slides": [
        {
            "index": i + 1,
            "role": ["title", "problem", "conclusion"][i] if i < 3 else "result",
            "title": f"Slide {i + 1}",
            "claim": f"Claim statement {i + 1} with 12.5% value.",
            "bullets": [f"bullet {i + 1}.a", f"bullet {i + 1}.b"],
            "speaker_notes": f"transition note {i + 1}",
            "numeric_inference": False,
            "evidence": [{
                "source_id": "materials/paper.pdf",
                "locator": f"p{i + 1} §{i + 1}.1 Fig.{i + 1}",
                "quote": f"verbatim text with 12.5% value for slide {i + 1}",
                "kind": "figure",
                "fidelity": "verbatim",
                "uncertain": False,
            }],
        } for i in range(n)]}


def make_template(tmp: Path):
    """用 core 生成一个最小模板文件（作为模板继承测试输入）。"""
    draft = sample_draft(2)
    tpl = tmp / "template.pptx"
    ok, err, _ = core.build_pptx(draft, tpl, template_path=None)
    assert ok, err
    return tpl


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="slides01-selftest-"))
    try:
        # 1. --help
        r = run(["--help"])
        check("main.py --help 退出码 0", r.returncode == 0, r.stderr.strip()[:120])

        # 2. 空输入目录
        empty = tmp / "empty_in"
        empty.mkdir(parents=True)
        empty_out = tmp / "empty_out"
        r = run(["scaffold", "--input", str(empty), "--output", str(empty_out)])
        res = json.loads(r.stdout)
        check("空输入：scaffold 退出码 0", r.returncode == 0, r.stderr.strip()[:120])
        rj = json.loads((empty_out / "result.json").read_text(encoding="utf-8"))
        check("空输入：status=insufficient_evidence",
              rj.get("status") == "insufficient_evidence", str(rj.get("status")))

        # 3. 坏 JSON
        bad = tmp / "bad_in"
        bad.mkdir(parents=True)
        (bad / "case.json").write_text('{"case_id": "x", "output_contract": {broken',
                                       encoding="utf-8")
        bad_out = tmp / "bad_out"
        r = run(["scaffold", "--input", str(bad), "--output", str(bad_out)])
        rj = json.loads((bad_out / "result.json").read_text(encoding="utf-8"))
        check("坏 JSON：不崩溃且写 result.json",
              r.returncode == 0 and "case_id" in rj, r.stderr.strip()[:120])

        # 4. 缺输入目录
        missing_out = tmp / "missing_out"
        r = run(["scaffold", "--input", str(tmp / "does_not_exist"),
                 "--output", str(missing_out)])
        rj = json.loads((missing_out / "result.json").read_text(encoding="utf-8"))
        check("缺输入目录：不崩溃且写 result.json",
              r.returncode == 0 and "status" in rj, r.stderr.strip()[:120])

        # 5. 无模板 build + 校验
        draft = sample_draft()
        dp = tmp / "draft.json"
        dp.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        pptx = tmp / "out.pptx"
        r = run(["build-pptx", "--draft", str(dp), "--out", str(pptx)])
        okv, verr = core.validate_pptx(pptx)
        check("无模板 build：pptx 可打开可解析", r.returncode == 0 and okv,
              (verr or "") + r.stderr.strip()[:120])

        # 6. 模板继承路径
        tpl = make_template(tmp)
        pptx2 = tmp / "out_tpl.pptx"
        r = run(["build-pptx", "--draft", str(dp), "--out", str(pptx2),
                 "--template", str(tpl)])
        info = json.loads(r.stdout)
        okv2, verr2 = core.validate_pptx(pptx2)
        check("模板路径：继承模板且可打开",
              r.returncode == 0 and okv2 and info.get("inherited_template"),
              (verr2 or "") + r.stderr.strip()[:120])

        # 7. validate 识别缺口
        bad_draft = {"slides": [{"index": 1, "role": "result", "claim": "x",
                                 "evidence": [{"source_id": "s", "locator": "l"}]}]}
        bdp = tmp / "bad_draft.json"
        bdp.write_text(json.dumps(bad_draft), encoding="utf-8")
        r = run(["validate", "--draft", str(bdp)])
        j = json.loads(r.stdout)
        check("validate：缺 quote 报 error", r.returncode == 1 and not j.get("ok"),
              str(j.get("errors")))

        # 8. 确定性（两次 build 字节一致）
        r = run(["build-pptx", "--draft", str(dp), "--out", str(tmp / "d1.pptx")])
        r = run(["build-pptx", "--draft", str(dp), "--out", str(tmp / "d2.pptx")])
        h1 = hashlib.sha256((tmp / "d1.pptx").read_bytes()).hexdigest()
        h2 = hashlib.sha256((tmp / "d2.pptx").read_bytes()).hexdigest()
        check("确定性：两次 build 字节一致", h1 == h2, f"{h1[:12]} vs {h2[:12]}")

        # 9. finalize 合并
        fin_out = tmp / "fin_out"
        r = run(["finalize", "--input", str(empty), "--output", str(fin_out),
                 "--draft", str(dp), "--pptx", str(pptx)])
        rj = json.loads((fin_out / "result.json").read_text(encoding="utf-8"))
        check("finalize：合并 evidence_map 与 status",
              r.returncode == 0 and isinstance(rj.get("evidence_map"), list),
              r.stderr.strip()[:120])

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [c for c in CHECKS if not c[1]]
    for name, ok, detail in CHECKS:
        print(("PASS" if ok else "FAIL") + f"  {name}" +
              (f"  [{detail}]" if detail else ""))
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
