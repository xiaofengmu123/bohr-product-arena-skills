#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检，退出码 0 为通过。

覆盖：
  1. 空输入目录 / 坏 JSON / 缺输入三种降级场景
  2. output_contract 三种形状（dict / list / 缺失）的镜像正确性
  3. render -> verify -> export -> finalize -> validate 全链路
  4. 箭头方向几何回读：篡改方向必须被 verify 抓住
  5. 重复运行确定性（同输入两次渲染字节一致）

只用 Python 标准库，不依赖第三方包。运行：
    python -B scripts/selftest.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args, cwd=None):
    p = subprocess.run([sys.executable, "-B", MAIN] + args,
                       cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=120)
    try:
        out = json.loads(p.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        out = {"_raw": p.stdout.decode("utf-8", "replace")[:400]}
    return p.returncode, out


def make_inputs(base, case_obj, task_text="", extra=None):
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    if case_obj is not None:
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case_obj, f, ensure_ascii=False)
    if task_text:
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write(task_text)
    if extra:
        for name, content in extra.items():
            with open(os.path.join(inp, name), "wb") as f:
                f.write(content if isinstance(content, bytes)
                        else content.encode("utf-8"))
    return inp, out, work


def check(name, cond, detail=""):
    global failures
    print(("PASS " if cond else "FAIL ") + name + ((" | " + detail) if detail else ""))
    if not cond:
        failures += 1


failures = 0


def test_empty_input():
    base = tempfile.mkdtemp(prefix="sst-empty-")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)
    rc, res = run(["init-result", "--input", inp, "--out", out, "--work", work])
    rp = os.path.join(out, "result.json")
    check("空输入目录退出码 0", rc == 0)
    data = json.load(open(rp, encoding="utf-8"))
    check("空输入目录 result.json 合法且含 case_id", bool(data.get("case_id")))
    check("空输入目录 uncertainty 说明原因", len(data.get("uncertainty", [])) > 0)
    shutil.rmtree(base, ignore_errors=True)


def test_bad_json():
    base = tempfile.mkdtemp(prefix="sst-bad-")
    inp, out, work = make_inputs(base, None)
    with open(os.path.join(inp, "case.json"), "wb") as f:
        f.write(b'{"case_id": "x", "output_contract": {"a": 1}, ')  # 截断坏 JSON
    rc, res = run(["init-result", "--input", inp, "--out", out, "--work", work])
    rp = os.path.join(out, "result.json")
    data = json.load(open(rp, encoding="utf-8"))
    check("坏 JSON 不崩溃且产出骨架", os.path.isfile(rp) and data.get("case_id"))
    shutil.rmtree(base, ignore_errors=True)


def test_contract_shapes():
    # dict 形状
    base = tempfile.mkdtemp(prefix="sst-dict-")
    case = {"case_id": "c-dict",
            "output_contract": {"corrected_figure": {"path": "x.svg"},
                                "diff_report": ["a", "b"], "note": "hi"}}
    inp, out, work = make_inputs(base, case)
    rc, res = run(["init-result", "--input", inp, "--out", out, "--work", work])
    data = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("dict 契约字段全镜像", set(["corrected_figure", "diff_report", "note"])
          <= set(data.keys()))
    check("dict 契约值镜像为同型空值（嵌套键保留、叶子置 None）",
          data.get("corrected_figure") == {"path": None}
          and data.get("diff_report") == [] and data.get("note") is None)
    check("dict 契约 case_id 回填", data.get("case_id") == "c-dict")
    shutil.rmtree(base, ignore_errors=True)

    # list(字符串) 形状
    base = tempfile.mkdtemp(prefix="sst-list-")
    case = {"id": "c-list", "output_contract": ["a", "b", "c"]}
    inp, out, work = make_inputs(base, case)
    run(["init-result", "--input", inp, "--out", out, "--work", work])
    data = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("list 契约字段全镜像", set(["a", "b", "c"]) <= set(data.keys()))
    check("list 契约 case_id 从 id 回填", data.get("case_id") == "c-list")
    shutil.rmtree(base, ignore_errors=True)

    # list({name}) 形状
    base = tempfile.mkdtemp(prefix="sst-lobj-")
    case = {"case_id": "c-lobj",
            "output_contract": [{"name": "x", "type": "svg"},
                                {"name": "y", "type": "json"}]}
    inp, out, work = make_inputs(base, case)
    run(["init-result", "--input", inp, "--out", out, "--work", work])
    data = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("list({name}) 契约字段镜像", set(["x", "y"]) <= set(data.keys()))
    shutil.rmtree(base, ignore_errors=True)

    # 缺失契约
    base = tempfile.mkdtemp(prefix="sst-none-")
    case = {"case_id": "c-none"}
    inp, out, work = make_inputs(base, case)
    run(["init-result", "--input", inp, "--out", out, "--work", work])
    data = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("缺失契约用默认 schema", set(["editable_source_files", "export_files",
                                        "change_log"]) <= set(data.keys()))
    shutil.rmtree(base, ignore_errors=True)


def test_pipeline():
    base = tempfile.mkdtemp(prefix="sst-pipe-")
    inp, out, work = make_inputs(
        base, {"case_id": "c-pipe",
               "output_contract": {"corrected_figure": {"path": "figure.svg"},
                                   "export_files": [], "change_log": []}})
    # 材料：一个含关系描述的文本
    with open(os.path.join(inp, "material.txt"), "w", encoding="utf-8") as f:
        f.write("A activates B. B inhibits C. C activates D.\n")

    # 1. 骨架
    rc, _ = run(["init-result", "--input", inp, "--out", out, "--work", work])
    check("pipeline init-result 退出码 0", rc == 0)

    # 2. Agent 写 correction_model（模拟）
    model = {
        "title": "关系示意图", "case_id": "c-pipe",
        "entities": [
            {"id": "A", "label": "A", "evidence": {"id": "ev1", "quote": "A activates B", "locator": "material.txt:1", "source_ref": "material.txt"}},
            {"id": "B", "label": "B", "evidence": {"id": "ev2", "quote": "B inhibits C", "locator": "material.txt:1", "source_ref": "material.txt"}},
            {"id": "C", "label": "C", "evidence": {"id": "ev3", "quote": "C activates D", "locator": "material.txt:1", "source_ref": "material.txt"}},
            {"id": "D", "label": "D", "evidence": {"id": "ev4", "quote": "C activates D", "locator": "material.txt:1", "source_ref": "material.txt"}},
        ],
        "relations": [
            {"from": "A", "to": "B", "type": "activates", "direction": "A_to_B", "evidence": {"id": "ev1", "quote": "A activates B", "locator": "material.txt:1"}},
            {"from": "B", "to": "C", "type": "inhibits", "direction": "A_to_B", "evidence": {"id": "ev2", "quote": "B inhibits C", "locator": "material.txt:1"}},
            {"from": "C", "to": "D", "type": "activates", "direction": "A_to_B", "evidence": {"id": "ev3", "quote": "C activates D", "locator": "material.txt:1"}},
        ],
    }
    model_path = os.path.join(work, "correction_model.json")
    with open(model_path, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False)
    evidence = [{"id": "ev1", "claim": "A activates B", "quote": "A activates B",
                 "locator": "material.txt:1", "status": "confirmed", "basis": "text",
                 "maps_to": ["A", "B"]}]
    ev_path = os.path.join(work, "evidence_map.json")
    with open(ev_path, "w", encoding="utf-8") as f:
        json.dump(evidence, f, ensure_ascii=False)

    # 3. render
    svg_path = os.path.join(out, "figure.svg")
    rc, res = run(["render", "--model", model_path, "--svg", svg_path,
                   "--work", work])
    check("render 退出码 0", rc == 0, str(res)[:200])
    check("SVG 产出且可解析", os.path.isfile(svg_path))
    if os.path.isfile(svg_path):
        with open(svg_path, encoding="utf-8") as f:
            svg1 = f.read()
        check("SVG 含 data-evidence-quote", "data-evidence-quote" in svg1)
        check("SVG 含节点/边/图例分组",
              all(t in svg1 for t in ('id="nodes"', 'id="edges"', 'id="legend"')))

    # 4. verify
    verify_path = os.path.join(work, "verify.json")
    rc, res = run(["verify", "--model", model_path, "--svg", svg_path,
                   "--report", verify_path])
    check("verify 通过（正确箭头方向）", rc == 0, str(res)[:200])

    # 5. 篡改：翻转一条边，verify 必须失败
    if os.path.isfile(svg_path):
        tampered = svg_path.replace("figure.svg", "tampered.svg")
        with open(svg_path, encoding="utf-8") as f:
            t = f.read()
        # 把 A->B 边的 data-from/data-to 对调但保留几何（模拟撒谎的箭头）
        t2 = t.replace('data-from="A" data-to="B"', 'data-from="B" data-to="A"')
        with open(tampered, "w", encoding="utf-8") as f:
            f.write(t2)
        rc2, _ = run(["verify", "--model", model_path, "--svg", tampered,
                      "--report", os.path.join(work, "verify2.json")])
        check("篡改箭头方向被 verify 抓住（非 0 退出）", rc2 != 0)
        os.remove(tampered)

    # 5b. 几何篡改：保留 data-from/to 但把路径画反（箭头尖端落到 from 侧）
    if os.path.isfile(svg_path):
        import re as _re
        geo_tampered = svg_path.replace("figure.svg", "geo_tampered.svg")
        m = _re.search(r'(<path id="e0"[^>]* d=")([^"]*)(")', svg1)
        if m:
            nums = [float(x) for x in _re.findall(r"[-+]?\d*\.?\d+", m.group(2))]
            if len(nums) >= 8:
                rev = [nums[6], nums[7], nums[4], nums[5], nums[2], nums[3],
                       nums[0], nums[1]]
                newd = "M %g %g C %g %g %g %g %g %g" % tuple(rev)
                with open(geo_tampered, "w", encoding="utf-8") as f:
                    f.write(svg1[:m.start(2)] + newd + svg1[m.end(2):])
                rc3, _ = run(["verify", "--model", model_path,
                              "--svg", geo_tampered,
                              "--report", os.path.join(work, "verify3.json")])
                check("几何反向（尖端落在 from 侧）被 verify 抓住", rc3 != 0)
                os.remove(geo_tampered)
            else:
                check("几何篡改样本构造成功", False, "path 数值不足")
        else:
            check("几何篡改样本构造成功", False, "未找到 e0 path")

    # 6. export
    rc, res = run(["export", "--svg", svg_path, "--out", out, "--work", work,
                   "--name", "figure"])
    check("export 退出码 0", rc == 0, str(res)[:200])
    exp_path = os.path.join(work, "export_records.json")

    # 7. finalize
    rc, res = run(["finalize", "--result", os.path.join(out, "result.json"),
                   "--evidence", ev_path, "--model", model_path,
                   "--verify", verify_path, "--export", exp_path,
                   "--svg", svg_path])
    check("finalize 退出码 0", rc == 0, str(res)[:200])
    data = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("finalize 后 status 为 complete/partial", data.get("status") in
          ("complete", "partial"))
    check("result.json 契约字段 corrected_figure 存在", "corrected_figure" in data)
    check("result.json 含 change_log", len(data.get("change_log", [])) > 0)
    check("result.json 含 evidence_map", len(data.get("evidence_map", [])) > 0)
    check("result.json 含 provenance", len(data.get("provenance", [])) > 0)

    # 8. validate
    rc, res = run(["validate", "--result", os.path.join(out, "result.json"),
                   "--output-dir", out])
    check("validate 无硬错误", rc == 0, str(res)[:300])

    # 9. 确定性：再渲染一次字节一致
    svg2_path = os.path.join(work, "figure2.svg")
    run(["render", "--model", model_path, "--svg", svg2_path, "--work", work])
    with open(svg2_path, encoding="utf-8") as f:
        svg2 = f.read()
    check("重复渲染字节一致（确定性布局）", svg1 == svg2)

    shutil.rmtree(base, ignore_errors=True)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    print("== selftest: 关系图箭头校正与版面重排 Skill ==")
    test_empty_input()
    test_bad_json()
    test_contract_shapes()
    test_pipeline()
    print("-" * 60)
    if failures:
        print("FAILED: %d 项未通过" % failures)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
