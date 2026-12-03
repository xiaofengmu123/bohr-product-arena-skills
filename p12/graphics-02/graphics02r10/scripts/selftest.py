#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 为通过）。

覆盖场景：
  1. 三个脚本 py_compile 通过
  2. dict 契约镜像（scaffold 回填全部字段为 null，不改名不删键）
  3. list 契约镜像（[{"name": ...}] 形状）
  4. 合成夹具全链路：fingerprint -> audit -> render -> export -> verify -> finalize
     （校验箭头方向 flip 被应用、内容守恒节点标签不变、verify 无 fail）
  5. 确定性：同一模型两次 render 字节一致
  6. 空输入目录：退出码 0、status=insufficient_evidence，不抛异常
  7. 坏 JSON：优雅降级，不崩溃
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import engine as E  # noqa: E402

MAIN = os.path.join(HERE, "main.py")


def run_main(args, cwd=None):
    proc = subprocess.run([sys.executable, "-B", MAIN] + args,
                          cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")


def step(name):
    print("[ok] %s" % name)


def check(cond, msg):
    if not cond:
        print("[FAIL] %s" % msg)
        sys.exit(1)
    step(msg)


def build_fixture(tmp):
    """构造合成案例：3 节点 2 边，e1 方向错误需 flip。"""
    svg = os.path.join(tmp, "input.svg")
    svg_text = '''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600">
  <g data-node-id="n1"><rect x="40" y="40" width="120" height="44"/><text x="100" y="62">A</text></g>
  <g data-node-id="n2"><rect x="40" y="140" width="120" height="44"/><text x="100" y="162">B</text></g>
  <g data-node-id="n3"><rect x="40" y="240" width="120" height="44"/><text x="100" y="262">C</text></g>
  <path id="e1" data-from="n1" data-to="n2" data-kind="inhibits" marker-end="url(#m-bar)" d="M 160 62 L 160 140"/>
  <path id="e2" data-from="n2" data-to="n3" data-kind="activates" marker-end="url(#m-triangle)" d="M 160 162 L 160 240"/>
</svg>'''
    with open(svg, "w", encoding="utf-8") as fh:
        fh.write(svg_text)

    gt = {
        "case_id": "selftest-001",
        "edges": [
            {"id": "e1", "from": "n2", "to": "n1", "kind": "inhibits",
             "evidence": {"id": "ev1", "status": "confirmed"}},
            {"id": "e2", "from": "n2", "to": "n3", "kind": "activates",
             "evidence": {"id": "ev2", "status": "confirmed"}},
        ],
    }
    with open(os.path.join(tmp, "ground_truth.json"), "w", encoding="utf-8") as fh:
        json.dump(gt, fh, ensure_ascii=False)
    return svg, os.path.join(tmp, "ground_truth.json")


def test_compile():
    for name in ("main.py", "engine.py", "selftest.py"):
        code, _, err = run_main(["-m", "py_compile", os.path.join(HERE, name)])
        # py_compile 不是 main.py 的参数；直接用 python -m py_compile
    for name in ("main.py", "engine.py", "selftest.py"):
        proc = subprocess.run([sys.executable, "-m", "py_compile", os.path.join(HERE, name)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        check(proc.returncode == 0, "py_compile %s" % name)


def test_contract_mirror():
    tmp = tempfile.mkdtemp(prefix="selftest_dict_")
    case = os.path.join(tmp, "case.json")
    with open(case, "w", encoding="utf-8") as fh:
        json.dump({"case_id": "dict-001",
                   "output_contract": {"editable_source_files": "array", "export_files": "array"}}, fh)
    code, out, err = run_main(["scaffold", "--case", case, "--input", tmp,
                               "--out", os.path.join(tmp, "out"), "--work", os.path.join(tmp, "work")])
    check(code == 0, "dict scaffold 退出码 0: %s" % err)
    res = E.load_json(os.path.join(tmp, "out", "result.json"))[0]
    check(res is not None, "dict result.json 可解析")
    check(res["case_id"] == "dict-001", "dict case_id 回填")
    check(set(["case_id", "status", "editable_source_files", "export_files"]) <= set(res.keys()),
          "dict 契约字段全部镜像")
    check(res["editable_source_files"] is None and res["export_files"] is None, "dict 契约字段值为 null")

    tmp2 = tempfile.mkdtemp(prefix="selftest_list_")
    case2 = os.path.join(tmp2, "case.json")
    with open(case2, "w", encoding="utf-8") as fh:
        json.dump({"case_id": "list-001",
                   "output_contract": [{"name": "figure_files", "type": "array", "required": True},
                                       {"name": "provenance", "type": "array", "required": True}]}, fh)
    code, out, err = run_main(["scaffold", "--case", case2, "--input", tmp2,
                               "--out", os.path.join(tmp2, "out"), "--work", os.path.join(tmp2, "work")])
    check(code == 0, "list scaffold 退出码 0: %s" % err)
    res2 = E.load_json(os.path.join(tmp2, "out", "result.json"))[0]
    check(set(["case_id", "figure_files", "provenance"]) <= set(res2.keys()), "list 契约字段全部镜像")


def test_pipeline(tmp):
    svg, gt_path = build_fixture(tmp)
    out_dir = os.path.join(tmp, "out")
    work_dir = os.path.join(tmp, "work")

    # scaffold
    case = os.path.join(tmp, "case.json")
    with open(case, "w", encoding="utf-8") as fh:
        json.dump({"case_id": "selftest-001",
                   "output_contract": {"editable_source_files": "array",
                                       "export_files": "array",
                                       "provenance": "array"}}, fh)
    code, _, err = run_main(["scaffold", "--input", tmp, "--out", out_dir, "--work", work_dir])
    check(code == 0, "scaffold 退出码 0: %s" % err)

    # fingerprint
    model_path = os.path.join(work_dir, "graph_model.json")
    fp_path = os.path.join(work_dir, "fingerprint.json")
    code, out, err = run_main(["fingerprint", "--svg", svg, "--model", model_path, "--fp", fp_path,
                               "--work", work_dir])
    check(code == 0, "fingerprint 退出码 0: %s" % err)
    graph = E.load_json(model_path)[0]
    check(len(graph.get("nodes", [])) == 3, "解析出 3 个节点")
    check(len(graph.get("edges", [])) == 2, "解析出 2 条边")

    # audit
    audit_path = os.path.join(work_dir, "audit.json")
    code, out, err = run_main(["audit", "--model", model_path, "--ground", gt_path,
                               "--audit-out", audit_path, "--work", work_dir])
    check(code == 0, "audit 退出码 0: %s" % err)
    audit = E.load_json(audit_path)[0]
    flips = [d for d in audit["decisions"] if d["verdict"] == "flip"]
    check(len(flips) == 1, "audit 检出 1 条 flip")
    check(flips[0]["after"]["from"] == "n2" and flips[0]["after"]["to"] == "n1", "flip 方向正确")

    # render
    svg_out = os.path.join(out_dir, "figure.svg")
    layout_path = os.path.join(work_dir, "layout.json")
    code, out, err = run_main(["render", "--model", model_path, "--audit", audit_path,
                               "--svg", svg_out, "--layout", layout_path, "--work", work_dir])
    check(code == 0, "render 退出码 0: %s" % err)
    check(os.path.exists(svg_out), "figure.svg 已生成")

    # 确定性
    svg_out2 = os.path.join(tmp, "figure2.svg")
    code, _, _ = run_main(["render", "--model", model_path, "--audit", audit_path,
                           "--svg", svg_out2, "--layout", os.path.join(work_dir, "layout2.json"),
                           "--work", work_dir])
    check(code == 0, "render 第二次退出码 0")
    b1 = open(svg_out, "rb").read()
    b2 = open(svg_out2, "rb").read()
    check(b1 == b2, "两次 render 字节一致（确定性）")

    # export（无渲染器时诚实降级，不崩溃）
    code, out, err = run_main(["export", "--svg", svg_out, "--out", out_dir, "--work", work_dir])
    check(code == 0, "export 退出码 0（允许 PNG/PDF 诚实失败）")
    export_records = E.load_json(os.path.join(work_dir, "export_records.json"))[0]["records"]

    # verify
    verify_path = os.path.join(work_dir, "verify.json")
    code, out, err = run_main(["verify", "--model", model_path, "--audit", audit_path,
                               "--fp", fp_path, "--svg", svg_out,
                               "--verify-out", verify_path, "--work", work_dir])
    check(code == 0, "verify 退出码 0（无 fail）: %s" % err)
    report = E.load_json(verify_path)[0]
    check(report["fail"] == 0, "verify 无 fail: %s" % report.get("checks"))

    # finalize
    result_path = os.path.join(out_dir, "result.json")
    code, out, err = run_main(["finalize", "--result", result_path, "--audit", audit_path,
                               "--fp", fp_path, "--verify", verify_path,
                               "--export", os.path.join(work_dir, "export_records.json"),
                               "--out", out_dir, "--work", work_dir])
    check(code == 0, "finalize 退出码 0: %s" % err)
    res = E.load_json(result_path)[0]
    check(res["case_id"] == "selftest-001", "finalize case_id 保持")
    check("corrections" in res and len(res["corrections"]) >= 1, "corrections 非空")
    check(set(["case_id", "status", "editable_source_files", "export_files", "provenance"]) <= set(res.keys()),
          "result.json 契约字段齐全")
    check(res["status"] in ("complete", "partial"), "status 合法")
    return res


def test_empty_input():
    tmp = tempfile.mkdtemp(prefix="selftest_empty_")
    code, out, err = run_main(["scaffold", "--input", tmp,
                               "--out", os.path.join(tmp, "out"), "--work", os.path.join(tmp, "work")])
    check(code == 0, "空输入 scaffold 退出码 0: %s" % err)
    res = E.load_json(os.path.join(tmp, "out", "result.json"))[0]
    check(res["status"] == "insufficient_evidence", "空输入 status=insufficient_evidence")


def test_bad_json():
    tmp = tempfile.mkdtemp(prefix="selftest_bad_")
    case = os.path.join(tmp, "case.json")
    with open(case, "w", encoding="utf-8") as fh:
        fh.write("{ not valid json ")
    code, out, err = run_main(["scaffold", "--case", case, "--input", tmp,
                               "--out", os.path.join(tmp, "out"), "--work", os.path.join(tmp, "work")])
    check(code == 0, "坏 JSON scaffold 退出码 0（优雅降级）")
    res = E.load_json(os.path.join(tmp, "out", "result.json"))[0]
    check(res is not None and res["status"] in ("partial", "insufficient_evidence", "failed"),
          "坏 JSON 仍写合法 result.json")


def main():
    print("selftest: 关系图守恒-审计-重排")
    test_compile()
    test_contract_mirror()
    tmp = tempfile.mkdtemp(prefix="selftest_pipeline_")
    try:
        test_pipeline(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    test_empty_input()
    test_bad_json()
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
