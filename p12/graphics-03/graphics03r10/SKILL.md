---
name: figure-local-edit
description: 在既有科研示意图（首选可编辑 SVG）上执行可溯源的局部修改，并保护未改动内容与连续版本（快照/差异/回滚/变更日志），最终交付可编辑源文件、真实导出件与满足输出契约的 result.json。适用于改标签、换配色、调箭头/版式、增删局部图元、按审稿意见逐条返修；不用于从零生成整幅插画、统计数值计算或论文正文写作。
version: 3.0.0
---

# 科研绘图·局部修改与连续版本保护（figure-local-edit）

## 1. 角色与适用场景

负责「既有图稿 → 局部修改 → 受保护的新版本 → 合规交付」的完整链路。判定成功不看美观，
只看四点可检验标准：① 每处改动都能指回材料中的明确指令（locator + 逐字 quote）；
② 未被指令触及的图元保持原样，改动只落在目标区间；③ 每次修改留下可回滚的快照、
差异与变更日志；④ 交付物同时含可编辑源文件、真实导出件与满足输出契约的 result.json。

适用：改标签、换配色、统一线宽/字号、调箭头方向与样式、增删局部图元、按审稿意见逐条返修、
「只更新第 (d) 面板」式局部返工。不适用：从零画全新插画、统计计算与拟合、海报美化、正文写作。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、待编辑材料路径、输出约束（可能含 `output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（SVG/PNG/PDF/数据表/审稿意见）由 case.json 指定路径，通常在 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名脑补标签、颜色、方向、坐标或单位。** 缺文本层的 PDF
用 pdftoppm/OCR 并如实标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`。

## 3. 输出契约

必须产出 `/app/output/result.json`，包含题目 `output_contract` 的**全部字段**（缺值回填
`null`/`[]`，不改名、不删未知键），并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "rsvg-convert",
     "status": "exported|not_exported", "note": ""}
  ],
  "provenance": [
    {"element": "labelA", "kind": "set_text", "evidence_id": "ev1",
     "source_ref": "case.json", "mapping": "text CNN -> Visual Encoder",
     "version": "v001", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev1", "claim_kind": "label_change", "claim": "...", "source_ref": "case.json",
     "locator": {"section": "task", "field": "task"}, "quote": "逐字原文",
     "status": "confirmed", "basis": "text", "maps_to": ["labelA"], "notes": ""}
  ],
  "sources": [{"ref": "figure.svg", "path": "/input/figure.svg", "used_for": "可编辑源图基线"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "patch", "detail": ""}],
  "version_history": [{"version": "v000", "parent": null, "message": "", "sha256": ""}],
  "current_version": "v001", "rollback_available": true,
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义见 `references/edit-grammar.md`；字段完整性与自检见 `references/contract-checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + v000 原始快照 |
| 1 计划 | 3–7 min | ≤20 | 实际材料 + 修改指令 → inventory + edit_plan.json（含证据） |
| 2 落盘导出 | 7–12 min | ≤20 | edit_plan.json → patch 新版本 → PNG/PDF → 不变量核对 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 回滚/修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/insufficient_evidence` 骨架，并把原始 SVG 复制为
   `work/current.svg`，提交 v000 只读基线。
2. **读图列清单**：`python scripts/main.py inventory ...` 列出 tag/id/文本/关键属性，
   与材料逐项对照；把「改什么、必须保留什么」写进 `edit_plan.json`（原子操作 + 证据），
   用 `python scripts/main.py plan ...` 做前置校验（目标存在 + 旧值匹配 + quote/locator 齐全）。
3. **落盘新版本**：`python scripts/main.py patch ...` 原子应用计划，核对未改动元素不变，
   提交 vNNN 快照与相邻 diff，写 `/app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export ...`；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **收尾**：`python scripts/main.py finalize ...`，逐条过 §6 清单；改坏了用
   `python scripts/main.py rollback --version vNNN` 回退后重做。

## 5. 证据溯源与连续版本保护规范

**证据溯源**：每条 edit op 必须带 `evidence`，含 `locator`（结构化定位）与 `quote`（逐字原文）；
缺任一者，`plan` 会将其列入 `ops_missing_evidence` 并警告。`status` 五态：`confirmed`（quote 支持）、
`inferred`（notes 写推理）、`pending_human`、`conflict`（两来源不一致都记录）、`not_reported`
（材料未记载，用于显式负向核验「未提到某标签/颜色/时间点」）。冲突不隐藏；不虚构引用、DOI、数值。

**连续版本保护**：原始输入永不覆盖（copy-on-write）。每次 patch 只改写目标元素的文本区间，
随后用「不变量摘要」核对：`protected` 清单中的 id 不得 changed/removed；非全局计划下 changed/removed
必须落在声明目标内；全局替换（`scope="global"`）仅放行 changed、仍禁未声明的 removed/added。
任何 collateral 改动都会写入 `degradations` 与 `uncertainty`，并把 status 降为 `partial`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→局部修改→导出」，不是套模板整图重画
- [ ] 每处改动与材料指令逐字一致，改错方向/颜色/标签的都被校验拦下
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖标签、箭头、配色、层级、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都有 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 改数据/改要求后能增量重放：改 edit_plan 重跑 plan+patch，无需整图重画
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录每次 patch、回滚与人工修改量

**创新增益（15）**
- [ ] 局部修改方法可说明（§5：原子操作 + 前置旧值校验 + 不变量核对）
- [ ] 版本链真实运行：快照、diff、rollback 都可用
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 原子操作语法与版本保护规范可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 SVG 源文件（只有 PNG/PDF）→ 先忠实重建为 SVG 或降级重绘，sources 标注「重建，需人工比对」。
- 缺文本层 PDF → 用 OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺字体 → 用系统字体替代并记录替换；无法嵌入则 font_check="none" 并写 uncertainty。
- 缺 SVG→PNG/PDF 转换器 → 保留 SVG 源文件，export_files 记 `not_exported` + reason，status 不冒充 complete。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不伪造评测分数与运行结果。

## 8. 脚本与文件

从 Skill 根目录调用，全部只用 Python 标准库（外部转换器经 subprocess 发现后调用）。
Skill 安装根通常是 `/skills/weekly-skill`；相对路径失效时改用它下面的绝对路径，
即 `/skills/weekly-skill/scripts/main.py`：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py inventory|plan|patch|diff|rollback|export|finalize|validate|selftest`
- `python -B scripts/selftest.py`  # 交付前自检

实现见 `scripts/editcore.py`（SVG 外科式编辑引擎）与 `scripts/versions.py`（版本保护与持久化）。
依赖：Python ≥ 3.8 标准库；导出需 cairosvg/rsvg-convert/inkscape/magick 之一（缺失则诚实降级）。
