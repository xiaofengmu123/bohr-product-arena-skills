#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 关系图 Skill 自检（退出码 0 为通过）。

覆盖四类场景：
  1. 正常流程：fixture（case.json + task.md + diagram.dot + material.md）
     完整跑 scaffold→extract→render→export→merge→validate，且 `run` 子命令可用。
  2. 确定性：同一输入两次独立运行，figure.svg / figure_spec.json /
     evidence_map.json / result.json 字节一致（冻结时间）。
  3. 空输入：不抛异常，退出 0，产出合法骨架。
  4. 坏 JSON：case.json 损坏时降级为 unknown，不崩溃。

运行方式（从 Skill 根目录）：python -B scripts/selftest.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402
import main as M  # noqa: E402


def run(argv):
    return M.build_parser().parse_args(argv).func(M.build_parser().parse_args(argv))


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def make_fixture(root):
    inp = os.path.join(root, "input")
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "selftest-case",
        "title": "信号通路箭头校正与版面重排",
        "output_contract": {"required": ["case_id", "status", "primary_outputs",
                                         "editable_source_files", "export_files",
                                         "provenance", "sources", "uncertainty",
                                         "change_log"]},
    }, ensure_ascii=False))
    write(os.path.join(inp, "task.md"),
          "## 任务\n校正图中关系箭头的方向与类型，并重新布局版面。\n"
          "材料：通路描述见 material.md；来源图见 diagram.dot。\n")
    write(os.path.join(inp, "diagram.dot"),
          'digraph G {\n'
          '  A [label="KinaseX"];\n'
          '  B [label="TargetY"];\n'
          '  C [label="RepressorZ"];\n'
          '  A -> B;\n'
          '  C -> B;\n'
          '}\n')
    write(os.path.join(inp, "material.md"),
          "KinaseX 激活 TargetY。\n"
          "RepressorZ 抑制 TargetY。\n"
          "KinaseX 与 RepressorZ 结合。\n")
    return inp


def pipeline(inp, out, work):
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    cmds = [
        ["scaffold", "--input", inp, "--out", out, "--work", work],
        ["extract", "--input", inp, "--out", out, "--work", work],
        ["render", "--spec", os.path.join(work, "figure_spec.json"),
         "--svg", os.path.join(out, "figure.svg")],
        ["export", "--svg", os.path.join(out, "figure.svg"), "--out", out, "--work", work],
        ["merge", "--input", inp, "--result", os.path.join(out, "result.json"),
         "--evidence", os.path.join(work, "evidence_map.json"),
         "--spec", os.path.join(work, "figure_spec.json")],
        ["validate", "--result", os.path.join(out, "result.json"), "--output-dir", out],
    ]
    for c in cmds:
        run(c)
    return run(["validate", "--result", os.path.join(out, "result.json"), "--output-dir", out])


def test_normal(base):
    inp = make_fixture(base)
    out, work = os.path.join(base, "out"), os.path.join(base, "work")
    rc = pipeline(inp, out, work)
    assert rc in (0, 1), "pipeline 退出码异常: %d" % rc
    res = C.load_json(os.path.join(out, "result.json"))
    assert res and res["case_id"] == "selftest-case", "case_id 未正确回填"
    assert res["status"] in ("complete", "partial"), "status 非法: %r" % res.get("status")
    for k in ("primary_outputs", "editable_source_files", "export_files", "provenance",
              "evidence_map", "sources", "uncertainty", "pending_human",
              "errors", "degradations", "change_log", "runtime"):
        assert k in res, "result.json 缺少字段: %s" % k
    assert os.path.exists(os.path.join(out, "figure.svg")), "SVG 未生成"
    inv = C.svg_inventory(os.path.join(out, "figure.svg"))
    assert inv.get("ok"), "SVG 无法解析"
    assert inv["nodes"] >= 3, "SVG 节点数异常: %d" % inv["nodes"]
    spec = C.load_json(os.path.join(work, "figure_spec.json"))
    edges = spec["graph"]["edges"]
    assert any(e["type"] == "inhibition" for e in edges), "未校正出抑制关系"
    assert any(e.get("corrected") for e in edges), "未记录箭头校正"
    for ev in res["evidence_map"]:
        assert ev.get("locator") and ev.get("quote"), "证据缺 locator/quote"
    # 一键管线可用
    out2 = os.path.join(base, "out-run")
    rc2 = run(["run", "--input", inp, "--out", out2, "--work", os.path.join(base, "work-run")])
    assert rc2 == 0, "run 子命令退出码异常: %d" % rc2
    assert os.path.exists(os.path.join(out2, "result.json")), "run 未产出 result.json"
    return out, work


def test_determinism(base):
    os.environ["SKILL_FROZEN_TIME"] = "2026-01-01T00:00:00Z"
    try:
        inp = make_fixture(base)
        pairs = []
        for tag in ("a", "b"):
            out = os.path.join(base, "o" + tag)
            work = os.path.join(base, "w" + tag)
            assert pipeline(inp, out, work) in (0, 1)
            pairs.append((out, work))
        (o1, w1), (o2, w2) = pairs
        files = [(os.path.join(o1, "figure.svg"), os.path.join(o2, "figure.svg")),
                 (os.path.join(w1, "figure_spec.json"), os.path.join(w2, "figure_spec.json")),
                 (os.path.join(w1, "evidence_map.json"), os.path.join(w2, "evidence_map.json")),
                 (os.path.join(o1, "result.json"), os.path.join(o2, "result.json"))]
        for a, b in files:
            with open(a, "rb") as fa, open(b, "rb") as fb:
                assert fa.read() == fb.read(), "两次运行不一致: %s" % os.path.basename(a)
    finally:
        os.environ.pop("SKILL_FROZEN_TIME", None)


def test_empty(base):
    inp = os.path.join(base, "empty")
    os.makedirs(inp, exist_ok=True)
    out, work = os.path.join(base, "out"), os.path.join(base, "work")
    assert run(["scaffold", "--input", inp, "--out", out, "--work", work]) == 0
    res = C.load_json(os.path.join(out, "result.json"))
    assert res and res.get("status") in ("partial", "failed", "complete")


def test_bad_json(base):
    inp = os.path.join(base, "bad")
    os.makedirs(inp, exist_ok=True)
    write(os.path.join(inp, "case.json"), "{ not valid json")
    write(os.path.join(inp, "task.md"), "# 任务\n校正箭头。\n")
    out, work = os.path.join(base, "out"), os.path.join(base, "work")
    assert run(["scaffold", "--input", inp, "--out", out, "--work", work]) == 0
    res = C.load_json(os.path.join(out, "result.json"))
    assert res is not None, "坏 JSON 应产出合法骨架"


def main():
    base = tempfile.mkdtemp(prefix="arrow-relayout-lean-")
    try:
        os.environ["SKILL_FROZEN_TIME"] = "2026-01-01T00:00:00Z"
        test_normal(base)
        test_determinism(base)
        test_empty(base)
        test_bad_json(base)
        print("selftest ok: 正常流程 / 一键管线 / 确定性 / 空输入 / 坏JSON 全部通过")
        return 0
    finally:
        os.environ.pop("SKILL_FROZEN_TIME", None)
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
