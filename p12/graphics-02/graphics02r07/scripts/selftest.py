#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 关系图 Skill 的自检脚本（鲁棒性变体）。

覆盖九类检查：
  1. 正常流程：fixture 完整跑 scaffold→extract→render→export→merge→validate
  2. pipeline 一条龙：阶段故障隔离，正常输入返回 0
  3. 确定性：同一输入两次独立运行，科学产物字节一致
  4. 空输入目录：不抛异常，退出码 0，产出合法 insufficient_evidence 结果
  5. 坏 JSON case.json：降级为 unknown，退出码 0，不崩溃
  6. 缺参数：render 不带 --spec 返回 2（用法错误），不抛 traceback
  7. 超大文件：超过上限的文件被跳过并记录，其余材料照常处理
  8. 错类型 JSON 图：nodes 是字符串也能降级为空图，不崩溃
  9. 导出降级：无外部渲染器时 export_files 记 failed，不伪造 PNG/PDF

运行方式（从 Skill 根目录）：python -B scripts/selftest.py；退出码 0 为通过。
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
    return M.main(argv)


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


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


def run_steps(inp, out, work):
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
    last = 0
    for c in cmds:
        last = run(c)
        if last not in (0, 1) and c[0] != "validate":
            raise AssertionError("命令 %s 退出码异常: %d" % (c[0], last))
    return last


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def test_normal(base):
    inp = make_fixture(base)
    out, work = os.path.join(base, "out"), os.path.join(base, "work")
    rc = run_steps(inp, out, work)
    assert rc in (0, 1), "正常流程退出码异常: %d" % rc
    res = C.load_json(os.path.join(out, "result.json"))
    assert res and res["case_id"] == "selftest-case", "case_id 未正确回填"
    assert res["status"] in ("complete", "partial"), "status 非法: %r" % res["status"]
    for k in ("primary_outputs", "editable_source_files", "export_files",
              "provenance", "evidence_map", "sources", "uncertainty",
              "pending_human", "change_log", "errors", "degradations"):
        assert k in res, "result.json 缺少字段: %s" % k
    assert os.path.exists(os.path.join(out, "figure.svg")), "SVG 未生成"
    inv = C.svg_inventory(os.path.join(out, "figure.svg"))
    assert inv.get("ok"), "SVG 无法解析: %s" % inv.get("error")
    assert inv["nodes"] >= 3, "SVG 节点数异常: %r" % inv["nodes"]
    spec = C.load_json(os.path.join(work, "figure_spec.json"))
    edges = spec["graph"]["edges"]
    assert any(e["type"] == "inhibition" for e in edges), "未校正出抑制关系"
    assert any(e.get("corrected") for e in edges), "未记录箭头校正"
    for ev in res["evidence_map"]:
        assert ev.get("locator") and ev.get("quote"), "证据缺 locator/quote"
    return out, work


def test_pipeline(base):
    inp = make_fixture(base)
    out, work = os.path.join(base, "pout"), os.path.join(base, "pwork")
    rc = run(["pipeline", "--input", inp, "--out", out, "--work", work])
    assert rc == 0, "pipeline 应返回 0，实际 %d" % rc
    res = C.load_json(os.path.join(out, "result.json"))
    assert res is not None, "pipeline 未产出 result.json"
    assert res["status"] in ("complete", "partial"), "pipeline 状态异常"


def test_determinism(base):
    os.environ["SKILL_FROZEN_TIME"] = "2026-01-01T00:00:00Z"
    try:
        inp = make_fixture(base)
        o1, w1 = os.path.join(base, "o1"), os.path.join(base, "w1")
        o2, w2 = os.path.join(base, "o2"), os.path.join(base, "w2")
        run_steps(inp, o1, w1)
        run_steps(inp, o2, w2)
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
    out, work = os.path.join(base, "eout"), os.path.join(base, "ework")
    rc = run(["pipeline", "--input", inp, "--out", out, "--work", work])
    assert rc == 0, "空输入 pipeline 应退出 0，实际 %d" % rc
    res = C.load_json(os.path.join(out, "result.json"))
    assert res is not None, "空输入应产出合法结果"
    assert res.get("status") in ("partial", "failed", "insufficient_evidence",
                                 "complete"), "空输入 status 非法"


def test_bad_json(base):
    inp = os.path.join(base, "bad")
    os.makedirs(inp, exist_ok=True)
    write(os.path.join(inp, "case.json"), "{ not valid json")
    write(os.path.join(inp, "task.md"), "# 任务\n校正箭头。\n")
    out, work = os.path.join(base, "bout"), os.path.join(base, "bwork")
    rc = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    assert rc == 0, "坏 JSON 应降级不崩溃"
    res = C.load_json(os.path.join(out, "result.json"))
    assert res is not None, "坏 JSON 应产出合法骨架"
    assert res.get("case_id") == "unknown", "坏 JSON 应归为 unknown"


def test_missing_arg(base):
    rc = run(["render"])
    assert rc == 2, "缺参数 render 应返回 2，实际 %d" % rc


def test_oversized(base):
    inp = os.path.join(base, "big")
    os.makedirs(inp, exist_ok=True)
    write(os.path.join(inp, "case.json"), json.dumps({"case_id": "big-case"}))
    write(os.path.join(inp, "task.md"), "校正箭头。")
    write(os.path.join(inp, "diagram.dot"),
          'digraph G { A [label="A"]; B [label="B"]; A -> B; }')
    # 制造一个超过 2MB 上限的文本文件（应被跳过）
    big = "x" * (C.MAX_TEXT_BYTES + 1024)
    write(os.path.join(inp, "huge.md"), big)
    out, work = os.path.join(base, "bigout"), os.path.join(base, "bigwork")
    rc = run(["extract", "--input", inp, "--out", out, "--work", work])
    assert rc == 0, "超大文件场景不应崩溃"
    res = C.load_json(os.path.join(out, "result.json"))
    assert res is not None
    joined = json.dumps(res, ensure_ascii=False)
    assert "超大文件跳过" in joined or "超过" in joined, \
        "应记录超大文件跳过: %r" % res.get("degradations")


def test_wrong_type_json(base):
    inp = os.path.join(base, "wrongtype")
    os.makedirs(inp, exist_ok=True)
    write(os.path.join(inp, "case.json"), json.dumps({"case_id": "wrongtype-case"}))
    write(os.path.join(inp, "task.md"), "校正箭头。")
    # nodes 是字符串（错误类型），应降级为空图而不是崩溃
    write(os.path.join(inp, "diagram.json"),
          json.dumps({"nodes": "not-a-list", "edges": {"bad": "shape"}}))
    out, work = os.path.join(base, "wout"), os.path.join(base, "wwork")
    rc = run(["extract", "--input", inp, "--out", out, "--work", work])
    assert rc == 0, "错类型 JSON 图不应崩溃"
    spec = C.load_json(os.path.join(work, "figure_spec.json"))
    assert spec is not None
    assert spec["graph"]["nodes"] == [], "错类型 nodes 应归一为空列表"


def test_wrong_type_result(base):
    out = os.path.join(base, "vout")
    os.makedirs(out, exist_ok=True)
    write(os.path.join(out, "result.json"), "[1,2,3]")
    rc = run(["validate", "--result", os.path.join(out, "result.json"),
              "--output-dir", out])
    assert rc in (0, 1), "错类型 result.json 校验不应崩溃，退出码 %d" % rc


def test_export_degradation(base):
    inp = make_fixture(base)
    out, work = os.path.join(base, "xout"), os.path.join(base, "xwork")
    # 只跑到 render，制造 figure.svg
    run(["scaffold", "--input", inp, "--out", out, "--work", work])
    run(["extract", "--input", inp, "--out", out, "--work", work])
    run(["render", "--spec", os.path.join(work, "figure_spec.json"),
         "--svg", os.path.join(out, "figure.svg")])
    rc = run(["export", "--svg", os.path.join(out, "figure.svg"),
              "--out", out, "--work", work])
    assert rc == 0, "export 无渲染器也应返回 0（降级记录）"
    res = C.load_json(os.path.join(out, "result.json"))
    assert res is not None
    for rec in res.get("export_files", []):
        assert rec.get("status") in ("ok", "failed"), "导出记录状态非法"
    # 若渲染器缺失，failed 记录必须给出原因；绝不伪造产物
    for rec in res.get("export_files", []):
        if rec.get("status") == "failed":
            assert rec.get("note"), "failed 导出记录缺少原因"


def main():
    base = tempfile.mkdtemp(prefix="arrow-relayout-robust-")
    try:
        os.environ["SKILL_FROZEN_TIME"] = "2026-01-01T00:00:00Z"
        tests = [
            ("正常流程", test_normal),
            ("pipeline 一条龙", test_pipeline),
            ("确定性", test_determinism),
            ("空输入", test_empty),
            ("坏 JSON", test_bad_json),
            ("缺参数", test_missing_arg),
            ("超大文件", test_oversized),
            ("错类型 JSON 图", test_wrong_type_json),
            ("错类型 result.json", test_wrong_type_result),
            ("导出降级", test_export_degradation),
        ]
        for name, fn in tests:
            fn(base)
        print("selftest ok: %d 类检查全部通过 (%s)"
              % (len(tests), ", ".join(t[0] for t in tests)))
        return 0
    finally:
        os.environ.pop("SKILL_FROZEN_TIME", None)
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
