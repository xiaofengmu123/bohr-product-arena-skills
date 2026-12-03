---
name: contextual-ai-editing-judgment
description: >
  在给定科研原稿与脚本候选清单上，逐项判断被确定性脚本圈出的“疑似 AI 式表达”在当前语境中
  是“应修改”还是“应保留”：把形式命中与编辑结论分开，保护承担定义、条件、方法顺序、证据限定
  与结论边界的正常学术表达。每项只输出候选编号、观察特征、严格二元判定、语境功能、逐字可回查
  依据与处理方向；不改写原文、不扩大候选范围。适用于科研写作类“语境判别：AI 特征是否构成
  编辑问题”任务，也适用于同类编辑复核。
version: 2.0.0
---

# 语境化编辑判定（contextual AI-editing judgment）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“语境化编辑复核引擎”：只对输入候选做严格二元判定，不把脚本命中
当成结论，不重写原文。

- **何时使用**：`/input/case.json` 的任务是“对脚本圈出的疑似 AI 式表达逐项判断 应修改/应保留”，
  且要求输出编号、特征、判定、语境功能、依据与处理方向时触发。
- **不使用**：全文润色/改写、无候选的通用校对、纯问答、与科研写作无关任务。
- **相对基础 Agent 的增益**：候选锚点自动定位（Word 黄色高亮 + 候选清单）、上下文索引
  （locator + 逐字 quote + 邻句）、形式命中与编辑结论分离、边界保护校验、逐项可回查。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、output_contract、候选清单、材料、锁定要求）与
  `/input/task.md`（题目与评分/运行约定）。
- 材料可能是 `.docx`、`.txt`/`.md` 或内联在 case.json；候选可能是显式清单（`candidates`/
  `candidate_list` 等键）或 Word 黄色高亮锚点。脚本用标准库 `zipfile`+`ElementTree` 解析
  docx 并识别高亮 run，**不依据文件名或领域标签补造候选**。
- 中间产物写 `/app/work/`；最终 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下以相对路径
  `scripts/main.py` 调用，路径参数用命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层 = 题目统一字段 + 固定附加字段（详见
`references/conventions.md`）：

- 题目统一字段：`case_id`（来自 `/input/case.json` 的 `id`/`case_id`，缺省按文件名 C0X 前缀
  推断）；`result`（逐项判定主结果）；`evidence`（来源、定位、依据）；`status`；`uncertainties`。
- 固定附加：`deliverables`（主产物路径清单）、`sources`、`uncertainty`、`pending_human`、
  `change_log`、`version_limits`、`errors`、`degradations`。
- `result[]` 每项含 `candidate_id / verdict / observed_features / contextual_function /
  evidence{locator,quote,context_quote} / handling_direction / protected_info`；`verdict`
  仅允许 `应修改 | 应保留`；`应保留` 必填 `protected_info`。
- 完整 schema 见 `references/conventions.md`。

## 4. 判定原则（形式命中 ≠ 编辑问题）

脚本命中比较句、编号结构、强调语、连接词等，只说明“被圈出”，不构成结论。判定须逐项回看
候选所在句、相邻句与段落，确认该表达是否承担实质学术功能：

1. 定位候选逐字文本与所在句，读相邻句（±2）与段落；挑战案例回看更远上下文（命题、伦理、
   理论框架、方法与价值表述）。
2. 判断语境功能：纯连接/程度排序/空泛强调 → 通常可删（应修改）；承载因果限定、临床/生态
   边界、证据限定、方法顺序、否定范围、结论边界、章节功能 → 必须保留（应保留）。
3. 遵守锁定要求与作者编辑范围：作者声明不可动的定义/条件/数值/限定不得主张删除或削弱。
4. 严重误伤定义：把承担正式定义、方法步骤、适用条件、否定范围或证据边界的候选判为应修改，
   并在处理方向中主张删除或削弱其关键功能。此类判定必须避免。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架与上下文索引，之后只做增量改进；任何阶段不得
编造数据、不得改写原文、不得扩大候选范围。**

- **Step 0 骨架**（0–3 分钟，约 4–8 次请求）：读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/context_index.json`、`material_index.json`、`contract_meta.json` 与
  `/app/output/result.json`（status=partial，result 为逐项占位）。空输入自动降级
  `insufficient_evidence`。
- **Step 1 语境证据抽取**（3–15 分钟，约 10–20 次请求）：读 context_index，逐候选核对
  quote/locator/邻句/段落与锁定要求；记录冲突与缺口，写回 material_index；quote 必须是材料
  原文字串，取不到标 `[无法解析]`。
- **Step 2 逐项判定**（15–30 分钟，约 15–25 次请求）：按 §4 原则逐项填 `result[]` 六要素；
  `应保留` 写 `protected_info`；缺项标 `[缺失]`/`[待确认]`，不硬填；不得新增候选、不得改写。
- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）：执行
  `python3 scripts/main.py evidence --result /app/output/result.json --index /app/work/context_index.json --work /app/work`
  再执行
  `python3 scripts/main.py check --result /app/output/result.json --index /app/work/context_index.json --work /app/work`
  按报告修正悬空编号、缺字段、非逐字 quote、越界与改写。
- **Step 4 收口**（40–50 分钟，约 5–8 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  回填 sources/uncertainty/change_log，status 在无悬空、无缺口、无越界且 deliverable 齐全时
  由 partial 提升为 complete；再手工补 pending_human；留 5–10 分钟余量。最终
  `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 6. 自检清单（逐条对应评分维度，详见 `references/checklist.md`）

- [ ] result.json 含 case_id + result/evidence/status/uncertainties + sources/uncertainty/
  pending_human/change_log，可被 json.load 读取
- [ ] 每项 verdict 仅 `应修改/应保留`；判断基于语境而非形式命中（R1）
- [ ] 每项有语境功能 + 逐字 quote + locator，quote 与材料一致（R2）
- [ ] 不改写原文、不扩大候选范围；应保留项写明保护内容，应修改项写明不可丢失信息（R3）
- [ ] 六要素齐全、编号可回原稿核对、无缺项无重复（R4）
- [ ] 体裁/编辑范围/锁定要求可配置，Word 锚点与候选清单读取方式明确（S3）
- [ ] 加载方式、依赖、模型/随机设置、输入 SHA-256、状态定义齐备（S4）
- [ ] 冲突/缺失/无法解析已写入 uncertainties/pending_human，无编造

完整清单与处置动作见 `references/checklist.md`；自动校验用 `scripts/main.py evidence/check`
与 `scripts/selftest.py`。

## 7. 降级策略

- 缺候选清单/缺高亮锚点：`insufficient_evidence`，不凭文件名或标签补候选。
- docx 解析失败/无黄色高亮：改用显式候选清单；均失败标 `[无法解析]`，写 `errors`。
- 候选无逐字文本：quote 写空串，`note` 标注，列入 `pending_human`，不硬填。
- 材料间口径冲突：并列各方 + 来源，标 `[冲突待确认]`，写 `uncertainty.conflicts`。
- 体裁/范围未给出：用默认科研体裁，`genre` 标 `unknown`，不影响逐项判定。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 空输入/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 候选锚点/上下文索引 |
| `scripts/main.py evidence` | Step 3 逐项校验：字段/二元判定/quote 逐字可回查/不越界 |
| `scripts/main.py check` | Step 3 结构一致性：全覆盖/无越界/无改写/status 诚实 |
| `scripts/main.py merge` | Step 4 合并报告、回填 sources/uncertainty、提升/降级 status |
| `scripts/selftest.py` | 最小夹具自检（完整流程/空输入/坏 JSON），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema/证据溯源/状态码）、`references/checklist.md`
（评分维度对齐清单与降级）。
