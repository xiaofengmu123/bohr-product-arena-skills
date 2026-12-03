#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— 交付前自检（仅依赖标准库）。

在临时目录构造“示意”输入（明确标注为示例，不冒充正式案例），依次跑通
discover → skeleton → index → merge → validate，并覆盖空目录、坏 JSON、
缺 output_contract 三类降级场景。全绿退出码 0，否则退出码 1。
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(*argv):
    return subprocess.run([sys.executable, "-B", MAIN] + list(argv),
                          capture_output=True, text=True)


def mk(pairs, root):
    for rel, content in pairs.items():
        path = os.path.join(root, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)


SAMPLE_CASE = json.dumps({
    "case_id": "selftest-demo-001",
    "task": "把示例材料中的关键结论拆成原子断言并绑定逐字证据。",
    "output_contract": {
        "assertions": {"type": "array", "items": {"type": "object"}},
        "evidence_map": {"type": "array"},
        "answer_summary": {"type": "string"},
        "sources": {"type": "array"},
        "notes": {"type": "string", "default": "（示例）无额外说明"},
    },
}, ensure_ascii=False)

SAMPLE_PAPER = (
    "Title: A synthetic demo study for selftest\n"
    "Authors: Alice Example; Bob Example\n\n"
    "Abstract\n"
    "Background: Disease D is common in adults.\n"
    "Methods: We enrolled 100 patients and measured biomarker B.\n"
    "Results: Biomarker B was elevated in 72 of 100 patients.\n"
    "Treatment X reduced B by 30 percent relative to placebo.\n\n"
    "Discussion\n"
    "The data support that X lowers B in this cohort.\n"
)

DRAFT = json.dumps({
    "contract_values": {"answer_summary": "（示例）X 降低 B 的摘要"},
    "assertions": [
        {
            "assertion_id": "A-demo-1",
            "text": "Biomarker B was elevated in 72 of 100 patients.",
            "subject": "Biomarker B", "relation": "was elevated in",
            "object": "72 of 100 patients",
            "relation_type": "observes", "scope": "this cohort",
            "polarity": "positive",
            "evidence": {"quote": "Biomarker B was elevated in 72 of 100 patients.",
                         "locator": "materials/paper.txt#par2",
                         "evidence_type": "quote"},
            "support_level": "direct", "confidence": "high",
            "source_id": "S-demo-paper",
        },
        {
            "assertion_id": "A-demo-2",
            "text": "Treatment X reduced B by 30 percent relative to placebo.",
            "subject": "Treatment X", "relation": "reduced",
            "object": "B by 30 percent relative to placebo",
            "relation_type": "decreases", "scope": "randomized comparison",
            "polarity": "positive",
            "evidence": {"quote": "Treatment X reduced B by 30 percent relative to placebo.",
                         "locator": "materials/paper.txt#par2",
                         "evidence_type": "quote"},
            "support_level": "direct", "confidence": "high",
            "source_id": "S-demo-paper",
        },
    ],
    "sources": [
        {"source_id": "S-demo-paper", "title": "A synthetic demo study for selftest",
         "authors": ["Alice Example", "Bob Example"], "year": 2026,
         "doi": None, "version": "v1", "file": "materials/paper.txt"},
    ],
    "uncertainty": ["（示例）样本量为示例值，非真实研究"],
}, ensure_ascii=False)


def build_demo(root):
    mk({
        "input/case.json": SAMPLE_CASE,
        "input/task.md": "# 示例任务\n拆断言并绑定证据。\n",
        "input/materials/paper.txt": SAMPLE_PAPER,
    }, root)


def check(result, *conds):
    for c in conds:
        if not c:
            print("FAIL:", result)
            return False
    return True


def main():
    failures = []
    base = tempfile.mkdtemp(prefix="np-selftest-")
    try:
        demo = os.path.join(base, "demo")
        build_demo(demo)
        inp, out, work = (os.path.join(demo, "input"),
                          os.path.join(demo, "output"),
                          os.path.join(demo, "work"))

        # 1. 全链路
        for cmd, args in [("discover", []), ("skeleton", []), ("index", []),
                          ("corpus", []), ("merge", ["--draft",
                          os.path.join(work, "draft_assertions.json")]),
                          ("validate", [])]:
            if cmd == "merge":
                with open(os.path.join(work, "draft_assertions.json"),
                          "w", encoding="utf-8") as f:
                    f.write(DRAFT)
            r = run(cmd, "--input", inp, "--output", out, "--work", work, *args)
            if r.returncode != 0:
                failures.append((cmd, "exit=%d" % r.returncode, r.stderr[:400]))
            else:
                print("ok:", cmd)

        result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        ok = check("full-chain", result.get("case_id") == "selftest-demo-001",
                   result.get("status") == "partial",
                   isinstance(result.get("assertions"), list),
                   isinstance(result.get("sources"), list),
                   len((result.get("nanopublication") or {}).get("assertions", [])) == 2,
                   result.get("answer_summary") == "（示例）X 降低 B 的摘要",
                   result.get("notes") == "（示例）无额外说明")
        if not ok:
            failures.append(("full-chain", "result 字段不符", ""))

        # 2. 引文逐字校验：改一个错误引文应被标 quote_unverified
        bad_draft = json.loads(DRAFT)
        bad_draft["assertions"][0]["evidence"]["quote"] = "Biomarker B was NOT elevated."
        with open(os.path.join(work, "draft_assertions.json"),
                  "w", encoding="utf-8") as f:
            json.dump(bad_draft, f, ensure_ascii=False)
        run("merge", "--input", inp, "--output", out, "--work", work,
            "--draft", os.path.join(work, "draft_assertions.json"))
        result2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        ev = result2["nanopublication"]["assertions"][0]["evidence"]
        if ev.get("quote_verified") is not False:
            failures.append(("quote-verify", "错误引文未被标记", str(ev)))
        else:
            print("ok: quote-verify")

        # 3. 空目录
        empty = os.path.join(base, "empty")
        os.makedirs(os.path.join(empty, "input"))
        os.makedirs(os.path.join(empty, "output"))
        os.makedirs(os.path.join(empty, "work"))
        r = run("skeleton", "--input", os.path.join(empty, "input"),
                "--output", os.path.join(empty, "output"),
                "--work", os.path.join(empty, "work"))
        if r.returncode != 0:
            failures.append(("empty-dir", "skeleton 非 0 退出", r.stderr[:300]))
        else:
            rj = json.load(open(os.path.join(empty, "output", "result.json"),
                                encoding="utf-8"))
            if rj.get("status") != "input_error":
                failures.append(("empty-dir", "status 非 input_error", rj.get("status")))
            else:
                print("ok: empty-dir")

        # 4. 坏 JSON
        bad = os.path.join(base, "badjson")
        mk({"input/case.json": "{not valid json",
            "input/task.md": "# 坏 JSON 场景\n"}, bad)
        r = run("skeleton", "--input", os.path.join(bad, "input"),
                "--output", os.path.join(bad, "output"),
                "--work", os.path.join(bad, "work"))
        if r.returncode != 0:
            failures.append(("bad-json", "skeleton 非 0 退出", r.stderr[:300]))
        else:
            rj = json.load(open(os.path.join(bad, "output", "result.json"),
                                encoding="utf-8"))
            if rj.get("status") != "input_error" or not rj.get("errors"):
                failures.append(("bad-json", "未记录 errors", rj.get("status")))
            else:
                print("ok: bad-json")

        # 5. 缺 output_contract → 回退标准结构
        nocontract = os.path.join(base, "nocontract")
        case_no = json.dumps({"case_id": "no-contract-001", "task": "读材料"},
                             ensure_ascii=False)
        mk({"input/case.json": case_no,
            "input/task.md": "# 无契约\n",
            "input/materials/paper.txt": SAMPLE_PAPER}, nocontract)
        r = run("skeleton", "--input", os.path.join(nocontract, "input"),
                "--output", os.path.join(nocontract, "output"),
                "--work", os.path.join(nocontract, "work"))
        rj = json.load(open(os.path.join(nocontract, "output", "result.json"),
                            encoding="utf-8"))
        if r.returncode != 0 or not isinstance(rj.get("assertions"), list):
            failures.append(("no-contract", "标准结构回退失败", rj.get("status")))
        else:
            print("ok: no-contract")

        # 6. 确定性：同一草稿 merge 两次，断言内容与 ID 一致（忽略时间戳）
        with open(os.path.join(work, "draft_assertions.json"),
                  "w", encoding="utf-8") as f:
            f.write(DRAFT)
        draft_arg = os.path.join(work, "draft_assertions.json")
        run("merge", "--input", inp, "--output", out, "--work", work,
            "--draft", draft_arg)
        a1 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        run("merge", "--input", inp, "--output", out, "--work", work,
            "--draft", draft_arg)
        a2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        a1 = a1["nanopublication"]["assertions"]
        a2 = a2["nanopublication"]["assertions"]
        if [x["assertion_id"] for x in a1] != [x["assertion_id"] for x in a2] \
           or [x["text"] for x in a1] != [x["text"] for x in a2]:
            failures.append(("determinism", "两次 merge 内容不一致", ""))
        else:
            print("ok: determinism")

    finally:
        # 保留失败现场的临时目录，便于排查；成功则清理
        if not failures:
            import shutil
            shutil.rmtree(base, ignore_errors=True)
        else:
            print("temp dir kept for inspection:", base)

    if failures:
        print("SELFTEST FAILED (%d)" % len(failures))
        for f in failures:
            print(" -", f)
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
