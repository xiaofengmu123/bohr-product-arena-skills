---
name: ai-feature-context-review
description: >
  对科研稿件中由确定性脚本圈出的疑似 AI 式表达候选项做语境化编辑复核：把“形式命中”与“应修改”分开，
  逐项输出候选编号、观察到的表达特征、二元判定（应修改/应保留）、语境功能、可回查依据与处理方向；
  不改写原文、不扩大候选范围，保护定义、方法顺序、证据限定与结论边界。
  产出逐一对齐统一输出字段的 result.json 与可逐项复核的证据映射。适用于“AI 特征是否构成编辑问题”类判别任务。
version: 2.0.0
---

# 科研写作语境判别：AI 特征是否构成编辑问题

## 1. 角色与何时使用

本 Skill 把通用模型约束为“语境化编辑复核器”：对每个候选单独做二元判定，把“命中了某种形式”
（脚本可确定）与“应该修改”（需要语境判断）分开。

- **何时使用**：当 `/input/case.json` 的任务属于对科研稿件中候选锚点的编辑问题判别，且产出为
  逐候选判定清单时触发。
- **不使用**：全文改写、扩写、润色、凭空写作、纯文献检索、无候选清单的通用编辑。
- **相对基础 Agent 的增益**：Word 锚点解析、候选清单对齐（无缺/无增/无重）、强制二元输出、
  语境功能与可回查依据分离、越界保护、缺失项显式标注、可复核 result.json。

核心不变式（每次判断前自问）：
1. 形式触发 ≠ 清单正式命中 ≠ 应修改；
2. 判定必须回到候选所在句及其功能上下文，不凭命中词机械判错；
3. 不扩大候选范围、不改写原文；改保留的定义/条件/方法顺序/证据边界不可丢。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、候选清单、锁定要求、材料路径）与 `/input/task.md`
  （题目、评分约定、统一输出字段）。
- Word 原稿（`.docx`，黄色高亮为候选锚点）从 case.json 指定的路径发现，通常位于 `/input/`
  或 `/input/materials/`；脚本用 zipfile + ElementTree 解析段落与高亮 run，失败时降级为
  `[无法解析]`，不依据文件名或领域标签补造内容。
- 候选清单可能位于 case.json 的 `candidates`/`candidate_list`/`items`/`anchors` 等键；
  脚本自动发现候选 ID 并保序。作者编辑范围、锁定要求、术语或研究设计说明按原键保留，
  不删除、不重命名。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = 题面统一输出字段 + 固定附加字段（完整 schema
见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `result`：主结果——逐候选判定清单 `judgments` 与覆盖率统计 `coverage`；
- `evidence`：每条判定的来源、定位、依据或差异记录（locator + 逐字 quote）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties`：未报告、冲突、权限和适用边界等不确定项；
- 附加字段 `sources` / `uncertainty` / `pending_human` / `change_log` / `errors` /
  `degradations` / `runtime`，用于可复核性，不覆盖题面字段语义。

每个 judgment 六项齐全：`candidate_id`、`observed_features`、`verdict`（仅 `应修改`/`应保留`）、
`contextual_function`、`evidence[]`（每条 locator + 逐字 quote）、`handling_direction`。
不改写原文：处理方向只说明“清什么、保什么”，不得给出改写句。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架（全部候选已列出、verdict 待填），之后只做
增量改进；任何阶段不得编造判定或依据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，全部候选 ID 已列出，verdict=null）。空输入/坏 JSON 自动降级，
  不崩溃。

- **Step 1 材料索引与锚点解析**（3–12 分钟，约 8–14 次请求）
  解析 Word 原稿，抽取段落文本与黄色高亮候选锚点；把候选 ID 与锚点对齐，为每条候选抽取
  所在句、相邻句、相邻段，写回 `material_index.json` 的 `candidates`/`alignment`
  （每条含 locator + 逐字 quote）。候选对不齐记为 `gaps`，多出/重复记为 `conflicts`。

- **Step 2 逐候选判定**（12–32 分钟，约 20–30 次请求）
  对每个候选：观察特征（普通语言描述）→ 语境功能（该处句子承担的论证角色）→ 二元判定 →
  可回查依据（locator + 逐字 quote，quote 必须来自材料原文字串）→ 处理方向（应修改：清什么/
  保留什么；应保留：保护什么）。写回 `/app/output/result.json` 与 `material_index.json`。

- **Step 3 一致性复核**（32–40 分钟，约 6–10 次请求）
  执行
  `python3 scripts/main.py evidence --result /app/output/result.json --index /app/work/material_index.json --work /app/work`
  再执行
  `python3 scripts/main.py check --result /app/output/result.json --index /app/work/material_index.json --work /app/work`
  按报告修正：候选缺漏/多出/重复、verdict 非二选一、缺 locator/quote、处理方向给出改写句、
  uncertainties 未覆盖待核标记。

- **Step 4 收口**（40–50 分钟，约 4–6 次请求）
  执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把 evidence/check 报告合并回 result.json（自动回填 sources/uncertainty/change_log/runtime，
  状态由 partial 提升为 complete 当且仅当：候选全覆盖、无多出、无重复、verdict 全为二选一、
  每条判定有 locator+quote 且 quote 命中材料）。再手工补 pending_human 与 limitations；
  最终执行 `python3 scripts/selftest.py`（退出码 0）后交付。留 5–10 分钟余量。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + result + evidence + status + uncertainties + 附加字段，可被 json.load 读取
- [ ] 每个候选输出：编号、特征、二元判定、语境功能、依据、处理方向六项齐全，无改写句
- [ ] 判定只用“应修改/应保留”，无模糊词；覆盖率 = 100%（无缺/无增/无重）
- [ ] 每条依据有 locator + 逐字 quote，quote 来自材料原文字串；语境功能与实际论证角色一致
- [ ] 形式触发未自动判错；改保留的定义/条件/否定/方法顺序/证据边界已显式保护
- [ ] 摘要/方法/结果/讨论/局限之间的语境互证无冲突；冲突标 `[冲突待确认]`
- [ ] 未确认/缺失/冲突/权限边界已写入 uncertainties/pending_human，无编造
- [ ] change_log 从骨架到成稿留痕；脚本自检退出码 0

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- **Word 解析失败**：用可用工具（zipfile 直读 document.xml / 渲染 / OCR）；仍失败标 `[无法解析]`，
  候选依据改从 case.json 给定文本取，缺原文标 `[缺失]`，不凭文件名/标签补内容。
- **候选 ID 与锚点对不齐**：保留候选清单全部 ID，判定依据仅用能定位到的原文；对不齐项写
  `uncertainties`（type=unreported/conflict），不删除候选、不臆造锚点。
- **缺作者范围/锁定要求/术语说明**：按最保守口径保护定义、条件、方法顺序、证据与结论边界，
  并在 `pending_human` 标注缺失项。
- **材料冲突/口径冲突**：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- **脚本运行失败**：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- **输入为空/坏 JSON/坏编码**：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + Word 锚点解析 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote 逐字命中） |
| `scripts/main.py check` | Step 3 候选覆盖/二元判定/越界/待核标记检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，自动回填 sources/uncertainty |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
