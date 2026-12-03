# -*- coding: utf-8 -*-
"""按识别出的协作模式，生成一个可安装的 DSH 插件包。

产物结构（写在 <output>/plugin/ 下）：
    SKILL.md                # 插件本体（frontmatter: name/description/version）
    README.md               # 安装/调用/交接说明
    scripts/process.py      # 确定性执行脚本（标准库）
    references/rules.md     # 该协作环节的规则与检查清单
    input_normalized.json   # 归一化后的交接数据（process.py 的输入）

process.py 是通用脚本，按 input_normalized.json 里的 pattern 分流执行，
保证同一输入重复运行结果一致。
"""
from __future__ import annotations

import json
from pathlib import Path

from io_utils import kebab

PATTERNS = ("screening_merge", "figure_review", "handoff")

PATTERN_LABEL = {
    "screening_merge": "双人独立筛选结果合并",
    "figure_review": "论文图件与原图/裁剪位置核对",
    "handoff": "研究材料在成员之间的交接与接力",
}

PROCESS_PY = '''# -*- coding: utf-8 -*-
"""该协作插件的确定性执行脚本：读取 input_normalized.json，产出协作产物。

仅依赖标准库。用法：
    python3 -B scripts/process.py --input input_normalized.json --output <outdir>
缺省输出到脚本同级的 ../artifact.md 与 ../result.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

INC = "include"
EXC = "exclude"
DIS = "discuss"


def load(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def normalize_decision(v):
    s = str(v).strip().lower()
    if s in {"include", "in", "yes", "y", "留", "纳入", "保留", "入选", "1", "true", "接受", "同意"}:
        return INC
    if s in {"exclude", "ex", "no", "n", "排除", "剔除", "不纳入", "0", "false", "拒绝"}:
        return EXC
    if s in {"discuss", "maybe", "unclear", "讨论", "不确定", "待定", "存疑"}:
        return DIS
    return None


def cell(v):
    s = str(v).replace("|", "/").replace("\\n", " ").strip()
    return s if s else "—"


def screening(data, outdir):
    items = data.get("items") or []
    disagreements, agreed = [], []
    for it in items:
        key = str(it.get("key") or it.get("id") or "")
        title = it.get("title") or ""
        decs = []
        for d in it.get("decisions") or []:
            if isinstance(d, dict):
                party = d.get("party") or d.get("who") or d.get("author") or "?"
                dec = normalize_decision(d.get("decision") or d.get("value"))
                reason = d.get("reason") or d.get("note") or d.get("comment") or ""
                if dec:
                    decs.append({"party": party, "decision": dec, "reason": reason})
        if not decs:
            continue
        kinds = {d["decision"] for d in decs}
        row = {"key": key, "title": title, "decisions": decs}
        if len(kinds) > 1:
            disagreements.append(row)
        else:
            agreed.append(row)
    lines = []
    lines.append("# 文献筛选合并结果")
    lines.append("")
    lines.append("- 记录数：%d；需讨论分歧：%d；已一致：%d" % (len(items), len(disagreements), len(agreed)))
    lines.append("- 规则：双方决策不同即列为待讨论；最终决定由双方讨论后写入 `final` 字段，避免逐行对表。")
    lines.append("")
    if disagreements:
        lines.append("## 待讨论（意见不一致）")
        lines.append("")
        lines.append("| 文献编号 | 标题 | 成员 | 决策 | 理由 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for r in disagreements:
            for i, d in enumerate(r["decisions"]):
                lines.append("| %s | %s | %s | %s | %s |" % (
                    cell(r["key"]) if i == 0 else "", cell(r["title"]) if i == 0 else "",
                    cell(d["party"]), cell(d["decision"]), cell(d["reason"])))
        lines.append("")
    if agreed:
        lines.append("## 已一致")
        lines.append("")
        lines.append("| 文献编号 | 标题 | 共同决策 |")
        lines.append("| --- | --- | --- |")
        for r in agreed:
            lines.append("| %s | %s | %s |" % (cell(r["key"]), cell(r["title"]),
                                              cell(r["decisions"][0]["decision"])))
        lines.append("")
    artifact = outdir / "artifact.md"
    artifact.write_text("\\n".join(lines), encoding="utf-8")
    return {"disagreements": len(disagreements), "agreed": len(agreed),
            "artifact": "artifact.md"}


def figure(data, outdir):
    items = data.get("items") or []
    rows = []
    for it in items:
        key = it.get("key") or it.get("figure") or it.get("id") or ""
        ann = it.get("annotations") or []
        rows.append({"key": key,
                     "manuscript_ref": it.get("manuscript_ref") or it.get("figure_file") or "",
                     "source_image": it.get("source_image") or it.get("original") or "",
                     "crop": it.get("crop") or {},
                     "annotations": ann})
    lines = ["# 图件核对记录", "",
             "- 图件数：%d" % len(rows),
             "- 用途：把稿中小图与共享目录原图一一关联并标出裁剪区域，合作者批注可直接落在记录上。", ""]
    lines.append("| 图号 | 稿中引用 | 原图 | 裁剪区域(x,y,w,h) | 批注数 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for r in rows:
        c = r["crop"]
        crop_txt = "%s,%s,%s,%s" % (c.get("x", ""), c.get("y", ""), c.get("w", ""), c.get("h", "")) if c else "未标注"
        lines.append("| %s | %s | %s | %s | %d |" % (cell(r["key"]), cell(r["manuscript_ref"]),
                                                     cell(r["source_image"]), cell(crop_txt), len(r["annotations"])))
    lines.append("")
    lines.append("## 批注")
    lines.append("")
    if any(r["annotations"] for r in rows):
        for r in rows:
            for a in r["annotations"]:
                who = a.get("author") or a.get("who") or "?"
                txt = a.get("text") or a.get("comment") or ""
                lines.append("- **[%s] %s**：%s" % (cell(r["key"]), cell(who), cell(txt)))
    else:
        lines.append("暂无批注。")
    lines.append("")
    artifact = outdir / "artifact.md"
    artifact.write_text("\\n".join(lines), encoding="utf-8")
    return {"figures": len(rows), "annotations": sum(len(r["annotations"]) for r in rows),
            "artifact": "artifact.md"}


def handoff(data, outdir):
    items = data.get("items") or []
    lines = ["# 材料交接记录", "", "- 交接条数：%d" % len(items), ""]
    lines.append("| 编号 | 交接物 | 发起人 | 接手人 | 说明 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for it in items:
        lines.append("| %s | %s | %s | %s | %s |" % (
            cell(it.get("key") or it.get("id") or ""), cell(it.get("artifact") or it.get("item") or ""),
            cell(it.get("from") or it.get("owner") or ""), cell(it.get("to") or it.get("next") or ""),
            cell(it.get("note") or it.get("comment") or "")))
    lines.append("")
    artifact = outdir / "artifact.md"
    artifact.write_text("\\n".join(lines), encoding="utf-8")
    return {"handoffs": len(items), "artifact": "artifact.md"}


def main(argv):
    args = {"input": "input_normalized.json", "output": "."}
    i = 1
    while i < len(argv):
        if argv[i] in ("--input", "-i"):
            args["input"] = argv[i + 1]; i += 2
        elif argv[i] in ("--output", "-o"):
            args["output"] = argv[i + 1]; i += 2
        else:
            i += 1
    src = Path(args["input"]).resolve()
    outdir = Path(args["output"]).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        out = {"status": "insufficient_evidence", "errors": ["missing input_normalized.json"],
               "artifact": None}
        (outdir / "plugin_result.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    data = load(src)
    pattern = data.get("pattern") or "handoff"
    if pattern == "screening_merge":
        summary = screening(data, outdir)
    elif pattern == "figure_review":
        summary = figure(data, outdir)
    else:
        summary = handoff(data, outdir)
    out = {"case_id": data.get("case_id"), "status": "ok", "pattern": pattern,
           "summary": summary, "artifact": summary.get("artifact")}
    (outdir / "plugin_result.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
'''


def build_plugin(output_dir, spec):
    """spec 字段：pattern, name, description, title, roles, handoff_unit, rules。

    返回写入的关键文件相对路径字典。
    """
    pkg = Path(output_dir) / "plugin"
    (pkg / "scripts").mkdir(parents=True, exist_ok=True)
    (pkg / "references").mkdir(parents=True, exist_ok=True)

    pattern = spec.get("pattern") or "handoff"
    if pattern not in PATTERNS:
        pattern = "handoff"
    name = spec.get("name") or kebab(spec.get("title") or "research-collab-plugin")
    description = spec.get("description") or (
        "协作环节插件：%s。双方先各自记录，再合并/核对并落到最终记录。" % PATTERN_LABEL[pattern])
    title = spec.get("title") or PATTERN_LABEL[pattern]
    roles = spec.get("roles") or ["成员A", "成员B"]
    unit = spec.get("handoff_unit") or "条目"
    rules = spec.get("rules") or []

    skill = [
        "---",
        "name: %s" % name,
        "description: %s" % description,
        "version: 1.0.0",
        "---",
        "",
        "# %s" % title,
        "",
        "## 角色与何时使用",
        "两位成员配合完成 %s：%s 各自留下自己的记录，%s 在另一端核对或补充。"
        % (PATTERN_LABEL[pattern], roles[0], roles[1] if len(roles) > 1 else "合作者"),
        "当需要把这一协作环节重复执行、并保留可追溯的共同产物时使用本插件。",
        "",
        "## 输入",
        "归一化后的交接数据放在 `input_normalized.json`：",
        "- `case_id`：案例标识",
        "- `pattern`：`%s`" % pattern,
        "- `items`：以 %s 为单位逐条列出" % unit,
        "",
        "## 执行",
        "```bash",
        "python3 -B scripts/process.py --input input_normalized.json --output .",
        "```",
        "脚本按 pattern 合并/核对 items，写出 `artifact.md` 与 `result.json`。",
        "",
        "## 规则",
    ]
    if rules:
        for r in rules:
            skill.append("- %s" % r)
    else:
        skill.append("- 只合并/核对材料中真实存在的信息，缺失标 `pending_human`，不编造。")
    skill += [
        "",
        "## 降级",
        "缺 `input_normalized.json` 时退出码 0，写 `insufficient_evidence` 的 result.json。",
        "",
        "## 自检",
        "- [ ] `process.py --help` 可运行（或直接运行不报错）",
        "- [ ] 同一 `input_normalized.json` 两次运行 `artifact.md` 一致",
    ]
    (pkg / "SKILL.md").write_text("\n".join(skill) + "\n", encoding="utf-8")

    readme = [
        "# %s 使用说明" % title,
        "",
        "## 安装",
        "把本目录整体放到 DSH 的 skill 扫描根（如 `~/.agents/skills/` 或项目 `.dsh/skills/`），",
        "DSH 会按 `SKILL.md` 的 frontmatter 发现并加载。",
        "",
        "## 调用",
        "```bash",
        "python3 -B scripts/process.py --input input_normalized.json --output .",
        "```",
        "## 材料交接",
        "两位成员按 `input_normalized.json` 的 `items` 结构各自填入自己的记录；",
        "合并/核对结果写入 `artifact.md`，逐条结论可回到输入条目核对。",
        "",
        "## 核对",
        "打开 `artifact.md` 查看分歧/批注清单；`result.json` 的 `summary` 给出计数。",
    ]
    (pkg / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")

    rules_doc = [
        "# 协作规则与检查清单（%s）" % PATTERN_LABEL[pattern],
        "",
        "## 通用规则",
        "- 关键结论必须能指回输入条目的逐字片段（locator + quote）。",
        "- 冲突信息不隐藏：双方不一致处全部列出并标 `disagreement`。",
        "- 缺失信息写 `pending_human` / `not_reported`，不编造 DOI、数值或结论。",
        "- 同一输入重复运行结果一致（确定性）。",
        "",
        "## 本环节规则",
    ]
    if rules:
        rules_doc += ["- %s" % r for r in rules]
    else:
        rules_doc.append("- 只处理材料中真实存在的信息。")
    rules_doc += [
        "",
        "## 检查清单",
        "- [ ] 每位成员都能从 artifact 找到自己那一步的记录",
        "- [ ] 接手方无需追问即可继续下一步",
        "- [ ] 分歧/批注被列出并可逐条核对",
    ]
    (pkg / "references" / "rules.md").write_text("\n".join(rules_doc) + "\n", encoding="utf-8")

    (pkg / "scripts" / "process.py").write_text(PROCESS_PY, encoding="utf-8")

    return {
        "plugin_dir": "plugin/",
        "plugin_skill": "plugin/SKILL.md",
        "readme": "plugin/README.md",
        "process_script": "plugin/scripts/process.py",
        "rules": "plugin/references/rules.md",
    }
