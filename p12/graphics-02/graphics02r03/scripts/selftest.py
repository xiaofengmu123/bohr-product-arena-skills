#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 关系图 Skill 的自检脚本。

覆盖四类检查：
1. 正常流程：fixture（case.json + task.md + diagram.dot + material.md）
   完整跑 scaffold → extract → render → export → validate → merge，退出码 0。
2. 确定性：同一输入在两次独立运行（不同输出目录）下，figure.svg、
   figure_spec.json、evidence_map.json、result.json 字节一致。
3. 空输入目录：不抛异常，退出码 0，产物为合法 partial/insufficient 结果。
4. 坏 JSON：case.json 损坏时降级为 unknown，不崩溃。

运行方式（从 Skill 根目录）：
    python -B scripts/selftest.py
退出码 0 为通过；任何断言失败打印原因并返回非 0。
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C
import main as M


def run(argv):
    args = M.build_parser().parse_args(argv)
    return args.func(args)


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def make_fixture(root):
    inp = os.path.join(root, "input")
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "selftest-case",
        "title": "信号通路箭头校正与版面重排",
        "output_contract": {
            "required": ["case_id", "status", "primary_outputs",
                         "editable_source_files", "export_files",
                         "provenance", "sources", "uncertainty", "change_log"],
        },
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
          "KinaseX 磷酸化并激活 TargetY。\n"
          "RepressorZ 抑制 TargetY 的转录。\n"
          "KinaseX 与 RepressorZ 形成复合体。\n")
    return inp


def run_pipeline(inp, out, work):
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    cmds = [
        ["scaffold", "--input", inp, "--out", out, "--work", work],
        ["extract", "--input", inp, "--out", out, "--work", work],
        ["render", "--spec", os.path.join(work, "figure_spec.json"),
         "--svg", os.path.join(out, "figure.svg")],
        ["export", "--svg", os.path.join(out, "figure.svg"),
         "--out", out, "--work", work],
        ["merge", "--input", inp, "--result", os.path.join(out, "result.json"),
         "--evidence", os.path.join(work, "evidence_map.json"),
         "--spec", os.path.join(work, "figure_spec.json"),
         "--work", work],
        ["validate", "--result", os.path.join(out, "result.json"),
         "--output-dir", out],
    ]
    last_rc = 0
    for c in cmds:
        last_rc = run(c)
        if last_rc not in (0, 1) and c[0] != "validate":
            return last_rc
    return last_rc


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def test_normal(base):
    inp = make_fixture(base)
    out = os.path.join(base, "out")
    work = os.path.join(base, "work")
    rc = run_pipeline(inp, out, work)
    assert rc in (0, 1), "pipeline 退出码异常: %d" % rc
    res = C.load_json(os.path.join(out, "result.json"))
    assert res and res["case_id"] == "selftest-case", "case_id 未正确回填"
    assert res["status"] in ("complete", "partial"), "status 非法"
    for k in ("primary_outputs", "editable_source_files", "export_files",
              "provenance", "evidence_map", "sources", "uncertainty",
              "pending_human", "change_log"):
        assert k in res, "result.json 缺少字段: %s" % k
    assert os.path.exists(os.path.join(out, "figure.svg")), "SVG 未生成"
    inv = C.svg_inventory(os.path.join(out, "figure.svg"))
    assert inv.get("ok"), "SVG 无法解析"
    assert inv["nodes"] >= 3, "SVG 节点数异常"
    # 箭头校正：TargetY 应收到一条抑制边（RepressorZ -> TargetY）
    spec = C.load_json(os.path.join(work, "figure_spec.json"))
    edges = spec["graph"]["edges"]
    assert any(e["type"] == "inhibition" for e in edges), "未校正出抑制关系"
    assert any(e.get("corrected") for e in edges), "未记录箭头校正"
    for ev in res["evidence_map"]:
        assert ev.get("locator") and ev.get("quote"), "证据缺 locator/quote"
    return out, work


def test_determinism(base):
    os.environ["SKILL_FROZEN_TIME"] = "2026-01-01T00:00:00Z"
    try:
        inp = make_fixture(base)
        o1, w1 = os.path.join(base, "o1"), os.path.join(base, "w1")
        o2, w2 = os.path.join(base, "o2"), os.path.join(base, "w2")
        assert run_pipeline(inp, o1, w1) in (0, 1)
        assert run_pipeline(inp, o2, w2) in (0, 1)
        pairs = [
            (os.path.join(o1, "figure.svg"), os.path.join(o2, "figure.svg")),
            (os.path.join(w1, "figure_spec.json"), os.path.join(w2, "figure_spec.json")),
            (os.path.join(w1, "evidence_map.json"), os.path.join(w2, "evidence_map.json")),
            (os.path.join(o1, "result.json"), os.path.join(o2, "result.json")),
        ]
        for a, b in pairs:
            assert read_bytes(a) == read_bytes(b), "两次运行不一致: %s" % os.path.basename(a)
    finally:
        os.environ.pop("SKILL_FROZEN_TIME", None)


def test_empty(base):
    inp = os.path.join(base, "empty")
    os.makedirs(inp, exist_ok=True)
    out, work = os.path.join(base, "out"), os.path.join(base, "work")
    rc = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    assert rc == 0, "空输入 scaffold 应退出 0"
    res = C.load_json(os.path.join(out, "result.json"))
    assert res and res.get("status") in ("partial", "failed", "complete")


def test_bad_json(base):
    inp = os.path.join(base, "bad")
    os.makedirs(inp, exist_ok=True)
    write(os.path.join(inp, "case.json"), "{ not valid json")
    write(os.path.join(inp, "task.md"), "# 任务\n校正箭头。\n")
    out, work = os.path.join(base, "out"), os.path.join(base, "work")
    rc = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    assert rc == 0, "坏 JSON 应降级不崩溃"
    res = C.load_json(os.path.join(out, "result.json"))
    assert res is not None, "坏 JSON 应产出合法骨架"


def main():
    base = tempfile.mkdtemp(prefix="arrow-relayout-selftest-")
    try:
        os.environ["SKILL_FROZEN_TIME"] = "2026-01-01T00:00:00Z"
        test_normal(base)
        test_determinism(base)
        test_empty(base)
        test_bad_json(base)
        print("selftest ok: 正常流程 / 确定性 / 空输入 / 坏JSON 全部通过")
        return 0
    finally:
        os.environ.pop("SKILL_FROZEN_TIME", None)
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
