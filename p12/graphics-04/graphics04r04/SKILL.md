---
name: sci-text-bilingual-editor
description: 科研图稿文字修正与中英双语排版（graphics-04）：从 SVG/图稿抽取全部文字，逐条修正拼写/术语/单位/格式/标签错误，按中英对照规则重排为可编辑双语 SVG，并做 PDF/PNG 导出与诚实自检。核心强化点是「降级与不确定性显式化」：每条修正都带 locator + 逐字 quote + confidence，缺数据/缺字体/无法识别一律如实标注 pending_human 或 uncertainty，绝不编造。适用于科研图的文字校对与中英双语排版；不用于统计数值计算、海报美化或论文正文写作。
version: 1.0.0
---

# 科研图稿·文字修正与中英双语排版（graphics-04）

## 1. 角色与适用场景

负责「来源图稿 → 文字抽取 → 修正与双语重排 → 可编辑交付件」的完整链路。输入是一张
科研图（通常为 SVG，也可能是带文字说明的图稿），任务是**修正其中的文字错误**并把
标签排成**中英双语**，交付可编辑源文件与可打开的导出件。

不适用：统计数值计算、整图重画（不改图形结构、不新增/删除科学实体）、海报美化、
论文正文写作。判定成功不看美观，只看三点：① 每个改动都能指回「原文 + 位置 + 理由」；
② 双语排版规范一致，改数据后能重跑；③ 交付物含可编辑 SVG 与真实 PNG/PDF。

## 2. 输入契约（运行时固定）

- `/input/case.json`：`case_id`、`task_instruction`、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（SVG / 图片 / 文本）由 case.json 指定，通常在 `/input/` 下。

**必须先读实际文件内容，禁止凭文件名或领域标签脑补文字、术语、数值或单位。**
SVG 用本包脚本抽取；栅格图需 OCR；PDF 优先 pdftotext。工作目录 `/app/work/`，
最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约（必须产出 result.json）

`/app/output/result.json` 必须：① 原样回填 `case.json` 中 `output_contract` 的
**全部字段**（dict 五字段与 list 七字段都兼容，缺值给 null/[]）；② 包含 `case_id`；
③ 补齐信封字段 `status / sources / uncertainty / pending_human / change_log /
errors / degradations / runtime`。`status` 四态：`ok | partial | insufficient_evidence | input_error`。

本包业务字段（若契约要求则回填）：

- `editable_source`：`{path, format:"svg", editable:true, layers, text_count, sha256}`
- `export_artifact`：`{png:{path,width,height,engine,fallback}, pdf:{path,pages,engine}}`
- `content_map`：每条文字修正 `{id, original, corrected_zh, corrected_en, error_kind,
  confidence, locator, quote, evidence_id, layout_mode}`
- `compliance_checks` / `exceptions`：自检结果与降级说明

字段语义与排版规则见 `references/contract_notes.md` 与 `references/bilingual_rules.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求、单次回复 16384 tokens**。分四阶段，任何阶段都不等
收尾才写文件；**前 3 分钟内必须先落盘一版 status=partial 的 result.json**，之后只做增量改进。

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → extraction_report.json + edit_spec.json |
| 2 应用导出 | 7–12 min | ≤20 | edit_spec.json → 双语 SVG → PNG/PDF → 校验 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用，先 `cd /skills/weekly-skill`）：

1. **落骨架**：`python scripts/main.py init`。读 case.json、建材料索引、写
   `/app/work/index.json` 与一版 partial `result.json`；读取失败也先写合法骨架。
2. **概览**：`python scripts/main.py inspect`。打印 output_contract、材料清单、
   可用光栅化器。
3. **抽取文字**：`python scripts/main.py extract --source <S#>`。逐字打印 SVG 中
   每个 `<text>` 的 id 与内容（带 locator）。读实际文字，逐条判定错误类型与修正，
   形成 `/app/work/edit_spec.json`（含 items + terminology，每条带 locator/quote/confidence）。
4. **应用修正**：`python scripts/main.py apply`。按 edit_spec 改写 SVG 为双语
   （英文主标签 + 中文副标签），产出 `/app/output/figure_bilingual.svg`。
5. **导出自检**：`python scripts/main.py export`（SVG→PNG/PDF），再
   `python scripts/main.py selfcheck`。
6. **收尾**：`python scripts/main.py finalize`。合并 content_map/uncertainty/pending_human，
   逐条过 §6 清单，修复不一致，置 status。

## 5. 证据溯源与不确定性规范（本包侧重点）

每个关键改动都必须能指回材料逐字片段：

- `content_map` 每条必须含 `locator`（结构化定位：source_id + 文件 + 元素 id）与
  `quote`（逐字原文）；缺任一者 selfcheck 直接报 FAIL。
- `confidence` 五态：`confirmed`（quote 支持改动）、`inferred`（合理推断，写理由）、
  `uncertain`（依据不足，写 pending_human）、`not_verifiable`（无法核实，**保留原文不猜**）、
  `conflict`（两来源不一致，都记录）。
- 栅格图无 OCR 时，读不出的文字写 `not_verifiable`；缺中文字体/渲染器写 `degradations`。
- 不虚构引用、DOI、数值、译名；缺失写 `pending_human` 或 `uncertainty`，不静默编造。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图稿→文字抽取→修正→双语重排→导出」，不是套模板
- [ ] 每个修正与来源逐字一致（拼写/术语/单位/标签/方向都不改错）
- [ ] 图中不出现材料中不存在的术语/数值/单位/译名
- [ ] 双语排版规范一致：字体、间距、行距、大小写逐项符合 references/bilingual_rules.md
- [ ] 覆盖标题、标签、图例、单位、子图编号等必要文字元素
- [ ] content_map 每条都能定位到来源（locator + quote），可独立复核

**使用增益（25）**
- [ ] 改数据后能重跑（改 edit_spec.json 重跑 apply/export）
- [ ] 输出可编辑 SVG，改标签不整张重画（文字不转曲）
- [ ] change_log 如实记录各阶段动作与返工轮次

**创新增益（15）**
- [ ] 文字错误分类方法可说明（references/bilingual_rules.md）
- [ ] 术语表驱动全图一致性回扫（terminology 与 items 同源）
- [ ] 导出前机械校验真实运行（selfcheck 有 PASS/FAIL）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次修正与排版
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 排版规范/检查清单/契约模板可复用
- [ ] 沉淀可分享的失败清单与经验（不预写正式答案）

交付前运行 `python scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 SVG 文本层（文字已转曲）→ 无法修正，保留原图并写 uncertainty + pending_human。
- 栅格图 → 用平台 OCR；无法 OCR 时标 `not_verifiable`，不猜文字。
- 缺字体 → 用 font-discovery 找替代并记录替换；无法嵌入则写 uncertainty。
- 无 SVG 光栅化器 → PNG 用纯标准库白底兜底，`exceptions` 记 failed/fallback，不伪造渲染。
- 材料缺失或矛盾 → 写 uncertainty；不确定的修正标「推测」，绝不编造术语/数值/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py init [--input /input --work /app/work --output /app/output]`
- `python scripts/main.py inspect`
- `python scripts/main.py extract [--source S2]`
- `python scripts/main.py apply [--source <S#|相对路径>]`
- `python scripts/main.py export`
- `python scripts/main.py finalize`
- `python scripts/main.py selfcheck`
- `python scripts/selftest.py`

## 9. 脚本不可用时的保底交付

若脚本运行失败，**不要交零产物**：直接读 `/input/case.json` 的 `output_contract`，
手写一份合法但可能不完整的 `/app/output/result.json`（`status=partial` 或
`input_error`），逐键回填；不确定字段保留 null/[] 并在 errors/uncertainty 说明。
至少再产出一个可编辑 SVG 与最小合法 PNG/PDF 兜底件，不得声称使用了不存在的工具。
