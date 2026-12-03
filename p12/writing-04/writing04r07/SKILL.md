---
name: context-sensitive-editing-review
description: >
  对科研稿件中被确定性脚本圈出的“疑似 AI 式表达”逐项做语境判别：把“命中某种形式”
  与“应该修改”分开，输出严格二选一的编辑结论（应修改 / 应保留）、语境功能、可回查
  依据与处理方向；保护承担定义、方法顺序、适用条件、否定范围、证据与结论边界的正常
  学术表达，不改写原文、不扩大候选范围。核心保证：每个候选编号都可回到原稿定位，
  每条结论带 locator + 逐字 quote，缺项/冲突/无法解析如实标注，产出可复核的
  result.json。适用于科研写作类“编辑判断”任务。
version: 1.0.0
---

# 语境判别：AI 特征是否构成编辑问题

## 1. 角色与何时使用

本 Skill 把通用模型约束为“语境化的编辑复核引擎”：只对给定候选清单逐项判断“应修改 /
应保留”，不生产改写稿，不追加候选，不把形式命中当作结论。

- **何时使用**：当 `/input/case.json` 的任务是“对脚本圈出的疑似 AI 式表达做二选一编辑
  判断”，且要求保护定义/条件/方法顺序/证据边界时触发。
- **不使用**：论文全文生成、改写润色、纯文献检索、与编辑判断无关的通用任务。
- **相对基础 Agent 的增益**：候选锚点确定性发现（docx 高亮解析）、形式触发与编辑结论
  分离、保护清单、候选-依据-结论三方对齐、缺项/越界检测、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、候选清单、作者编辑范围与
  锁定要求、术语/研究设计说明）与 `/input/task.md`（题目与评分约定）。
- 案例 Word 材料按题面提供，可能在 `/input/` 或 `/input/materials/` 子目录。`.docx` 用
  `scripts/main.py` 内置解析（zipfile + xml，识别黄色高亮候选锚点），**不依据文件名或
  领域标签补造内容**。脚本候选清单为候选编号的权威来源；docx 高亮与正则扫描仅作兜底。
- 中间产物写 `/app/work/`；最终 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入，缺省为 `/input`、`/app/output`、`/app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = 题目统一输出字段 + 附加字段 + `output_contract`
全部字段（未知键不改名、不删，缺值给 `null`/`[]`）：

- `case_id`：固定案例编号（优先取候选前缀 `C01/C02/C03/P01`，回退 `case.json` 的 `id`/`case_id`）；
- `result`：主结果，逐候选判断数组（schema 见下）；
- `evidence`：来源、定位、依据或差异记录（含 `source_files` 与 `candidate_map`）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties`：未报告、冲突、权限和适用边界（`uncertainty` 为其同义汇总）；
- `sources`：材料来源清单；`pending_human`：需人工确认项；
- `change_log`：每次改动的 `ts/step/note`；`errors`、`degradations`、`runtime`：异常与降级记录。

**每条判断（result[] 元素）**：`candidate_id`、`observed_features`（普通语言描述表达特征）、
`verdict`（严格二选一：`应修改` 或 `应保留`）、`contextual_function`（语境功能）、
`evidence`（`locator` 段落定位 + `quote` 逐字原文）、`handling_direction`（处理方向）。
完整 schema 见 `references/conventions.md`。

## 4. 语境判别方法（本 Skill 的核心判断逻辑）

对每个候选依次回答三问，三者严格分离：

1. **形式触发**：脚本命中了哪种 AI 式特征（比较句 / 程度词 / 编号结构 / 强调语 / 平行结构）？
   形式触发只标记候选，不自动构成编辑问题，也不自动等于清单正式命中。
2. **语境功能**：该表达在当前句、相邻句（必要时更远上下文）承担什么实际功能？
3. **编辑结论**：该功能是否构成真实编辑问题 → 二选一 `应修改` / `应保留`。

**保护清单（承担下列功能 → 必须 `应保留`，除非存在独立、可定位的具体问题）**：正式定义；
方法步骤顺序（“先…后…”）；纳入/排除/适用条件；否定范围（“不”的管辖）；因果限定
（关联 vs 因果）；证据与结论边界（“本研究”“提示”“初步表明”）；临床适用范围；承载数值/
单位/样本量/显著性/图注的句子；作者锁定或编辑范围之外的表达。

**修改清单（真实编辑问题 → `应修改`）**：无信息包装 / 空强调；与证据强度不符的夸大程度；
冗余编号或连接词堆叠；不影响功能的可删平行重复。

**处理方向（R3 编辑边界与保护）**：`应修改` 必须写清“只清理的对象 + 不可丢失的信息
（数据、限定、边界）”；`应保留` 必须写清“必须保护的功能”。**禁止改写原文、禁止扩大候选
范围、禁止把未命中句子列为处理对象。**

## 5. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须落盘 result.json 骨架与候选索引，之后只做增量改进；任何阶段
不得编造判断或依据。**

- **Step 0 读取与骨架**（0–3 分钟，4–8 次请求）：读取 `/input/case.json`、`task.md`；
  执行 `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`/app/output/result.json`（status=partial）。空输入/
  坏 JSON 自动降级为 `insufficient_evidence` / `input_error`，脚本不崩溃。

- **Step 1 候选与材料索引**（3–6 分钟，6–10 次请求）：解析 docx 正文与黄色高亮锚点，
  读取候选清单、作者编辑范围与锁定要求、术语说明；把每个锚点对齐到候选编号，逐条记录
  `locator + 逐字 quote + 相邻句 context`；冲突与缺口写 `conflicts`/`gaps`。

- **Step 2 逐候选判别**（6–11 分钟，16–24 次请求）：按第 4 节三问法逐项判断，**每判完
  一条立即增量写回 `result.json` 的 `result[]`**；依据必须是原文字串，取不到就标
  `[无法解析]`，结论不充分的候选在 `verdict` 仍给二选一并把疑虑写入 `uncertainties`。

- **Step 3 一致性复核**（11–13 分钟，4–8 次请求）：
  `python3 scripts/main.py evidence --draft /app/output/result.json --index /app/work/material_index.json --work /app/work`
  再执行 `check`（同参数）。按报告修正：悬空候选、越界候选、非二元结论、缺 locator/quote、
  缺字段、覆盖率缺口。

- **Step 4 收口**（13–15 分钟，2–4 次请求）：
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告，诚实回填 sources/uncertainties，状态提升为 `complete` 当且仅当全覆盖、无悬空、
  无缺口、无越界且 result 已产出；再补 `pending_human`，执行 `python3 scripts/selftest.py`
  通过后交付，留少量余量应对异常。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 为合法 JSON，含 case_id + output_contract 全字段 + status/sources/uncertainty/change_log
- [ ] 每个候选编号都在 result[] 中有且仅有一条判断，无越界、无重复、无缺项
- [ ] 每个 verdict 严格为“应修改 / 应保留”二选一，无第三值
- [ ] 每条判断有 locator + 逐字 quote，可回原稿核对；无裸结论、无装饰性依据
- [ ] 形式触发与编辑结论分离：没有仅因命中某形式就判“应修改”
- [ ] 保护清单全部落实：定义/条件/方法顺序/否定/证据与结论边界未被误判为应修改
- [ ] 应修改项的处理方向写清“只清理对象 + 不可丢失信息”，未误伤关键功能
- [ ] 未改写原文、未扩大候选范围；锁定与编辑范围之外的表达未被越界处理
- [ ] 冲突/缺失/无法解析/需人工确认已写入 uncertainties 与 pending_human，无编造
- [ ] change_log 从骨架到成稿逐次留痕；status 与实际完成度一致，不虚标 complete

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 docx / docx 解析失败：用可用工具（zipfile/渲染/OCR）；失败把该材料标 `[无法解析]`，
  不凭文件名或标签补写，status=partial 并写入 limitations。
- 候选清单缺失：以 docx 高亮锚点为兜底，按文档顺序编号并记 `pending_human` 待人工确认映射。
- 依据取不到原文：quote 标 `[无法解析]`，结论仍给二选一并说明不确定性。
- 材料间冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 作者锁定 / 编辑范围约束：锁定项一律 `应保留`，在 handling_direction 注明“受锁定约束”。
- 输入为空 / 坏 JSON / 坏编码 / 缺参数 / 超大文件：脚本不崩溃，写合法 result.json
  （`insufficient_evidence` / `input_error` / partial），超限文件跳过并记入 degradations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料/候选索引（空输入/坏 JSON/超大文件降级） |
| `scripts/main.py evidence` | Step 3 候选编号 / 二选一 / locator+quote 校验 |
| `scripts/main.py check` | Step 3 输出契约 / 覆盖率 / 越界 / 状态诚实性检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，诚实回填状态 |
| `scripts/main.py selfcheck` 或 `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
