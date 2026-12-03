---
name: fidelity-scientific-rewrite
description: >
  对科研稿件中被圈定（黄色高亮 + E0X 编号）的句段做保真改写：在既定编辑目标内压缩套话、重复与机械结构，
  重组句内信息、把抽象表态落到具体命题，同时逐句保住事实、条件、引文落点、证据关系与论断力度。
  每条关键结论/数值/引文都以 locator + 逐字 quote 溯源到 Word 原稿（细粒度 evidence_map），
  交付逐段可直接替换稿与保真核对表，缺证据处显式标注、绝不编造。
version: 2.0.0
---

# 科研写作·保真改写（fidelity-preserving scientific rewrite）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"圈定段落保真改写引擎"：**只改原稿中编号 + 黄色高亮定位的句段**，不判断"改不改"，
而是把指定句段改得真正更好，同时逐句保住原稿的事实、条件、引文落点、证据关系与论断力度。

- **何时使用**：当 `/input/case.json` 的任务属于科研写作的"保真改写 / 去 AI 味 / 指定段落重写"，
  输入含编号（E01—E08，公开案例 E01—E09）与高亮定位的 Word 原稿时触发。
- **不使用**：无材料凭空写作、只判断不重写、整篇自由润色、纯文献检索或问答类任务。
- **相对基础 Agent 的增益**：逐段诊断 → 保真改写 → 核对表三向对齐；细粒度 `evidence_map`
  （每条事实/数值/引文/论断力度都有 `locator` + 逐字 `quote`）；数字与引文的确定性程序检查；改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料与约束）与 `/input/task.md`（题面与评分/运行约定）。
- 材料按题面提供，通常在 `/input/` 或 `/input/materials/`：`.docx` 原稿、随附说明 `input.json`/`notes` 等。
  **不依据文件名或领域标签补造内容**；`.docx` 用脚本真实解析（见 `scripts/main.py extract`）。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径 `scripts/main.py` 调用，路径以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + 题目 `output_contract` 全部字段 + 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省取案例文件名（如 `C01`）；
- `result`：主结果。`result.passages` 逐段给出 `id`、`original`、`revised`、`change_summary`、
  `fidelity`（保留事实/引文落点/论断力度对照 + 风险标记）与 `evidence`（细粒度溯源）；
  `result.replacement_doc` 指向人读稿件 `/app/output/replacement.md`；
- `evidence`：全局证据映射，每条含 `claim_id`/`kind`/`locator`/`quote`/`revised_text`/`preserved`/`note`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources` / `uncertainties` / `pending_human` / `change_log`：来源、未确认/冲突/缺失、待人工项、改动留痕。

主稿件为可编辑 Markdown 写 `/app/output/replacement.md`：逐段给出**原文、可直接粘贴的替换稿、改动说明、
保真核对表**。每个事实性断言/数值/引文在稿件内以 `[S:claim_id]` 标来源，`claim_id` 必须能在
`result.json` 的 `evidence` 或 `/app/work/material_index.json` 的 `claims` 中按 `locator + quote` 回溯。
完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 `result.json` 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`/input/task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json` 与 `/app/output/result.json`
  （status=partial，`result.passages=[]`）。空输入时脚本自动降级为 `insufficient_evidence`。

- **Step 1 材料索引与证据抽取**（3–15 分钟，约 10–20 次请求）
  执行 `python3 scripts/main.py extract --input /input --work /app/work` 解析全部 `.docx`，
  定位编号 E01—E08 与黄色高亮 span，抽取原文（**locator + 逐字 quote**）写回 `material_index.json`
  的 `targets`/`claims`/`citations`，记录 `conflicts` 与 `gaps`。解析不到就标 `[无法解析]`，不凭文件名补写。

- **Step 2 逐段保真改写**（15–30 分钟，约 15–25 次请求）
  按第 5 节规则逐段产出 `revised` + `change_summary` + `fidelity` + `evidence`，写
  `/app/output/replacement.md` 与 `result.json` 的 `result.passages`。缺项标 `[缺失]` 或 `[待确认]`。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence` 再执行 `python3 scripts/main.py check`；
  按报告修正悬空 `[S:]`、缺 locator/quote、E01—E08 缺段、数字/引文缺失、核对表错位。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告并回填 `sources/uncertainties/version_limits`；状态仅在**无悬空、无缺 trace、无缺口且
  replacement.md 与 8 段替换稿齐备**时提升为 `complete`；手工补 `pending_human`；留 5–10 分钟余量。
  最终 `python3 scripts/selftest.py`（退出码 0）通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 保真改写规则（评分核心）

**只改圈定段**：仅处理 E01—E08（公开案例 E01—E09），未编号段落一字不动；黄色高亮定位具体表达，可在对应段内调整衔接，不得越段改写。

**去 AI 味动作（对应 R3）**：① 压缩趋势重报与同一结论换说法再说一遍；② 拆长句、重排句内信息，删"值得注意的是/综上所述/不难看出"等套话或把其落地；③ 抽象表态改为具体命题（"前景良好"→ 给出可检验的具体命题）；④ 机械结构改自然衔接。

**保真红线（触发即重大错误）**：不得新增或篡改关键数据、对象、方法、引文；不得把计划/构造示例/解释写成已完成研究；不得改反核心比较方向；不得把描述性关系写成因果；不得移动引文归属；不得扩大结论范围。删套话若丢失独有事实、必要限定或引文落点，不计入改善。

**保真核对表（对应 R4）**：每段给出原文、可粘贴替换稿、改动说明，以及逐项核对——保留的数值/单位/样本量、引文落点与归属、论断力度前后对照、`[待复核]` 项；原稿数字与引文在替换稿中要么保留、要么在核对表显式说明删除理由（引文不得删除或移位）。

## 6. 自检清单（逐条对应评分维度）

- [ ] `result.json` 合法且含 `case_id` + output_contract 全字段 + `status/sources/uncertainties/pending_human/change_log`
- [ ] 8 段（公开案例 9 段）替换稿完整、可直接粘贴，非提纲/写作建议/素材堆叠
- [ ] 每个数值/单位/样本量/引文/论断力度可在 `evidence` 或 material_index 回溯（locator + 逐字 quote）
- [ ] 每条 `[S:claim_id]` 有 locator + 逐字 quote；每条引文落点与归属与原稿一致，无装饰、无错配
- [ ] 摘要与结果、正文与核对表、方法与步骤无冲突；`[待确认]`/`[缺失]` 已显式标注
- [ ] 改动留痕（`change_log` 记录每次修改的 ts/step/note）
- [ ] 未确认/冲突/缺材料/缺软件如实写入 `uncertainties`/`pending_human`，无编造

完整清单与逐项处置见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 `.docx` 解析能力：用 `zipfile + ElementTree` 读 `word/document.xml`；失败把该材料标 `[无法解析]`，不凭文件名/标签补写。
- 高亮/编号缺省：以编号 E01—E08 与高亮两者任一为准；都无法定位时按可用部分产出 `partial` 并写 `limitations`。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 文献取不到全文：仅用给定元数据核对引文，缺失字段写 `unknown`，不杜撰 DOI。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 |
| `scripts/main.py extract` | Step 1 解析 .docx，抽取编号/高亮段落（locator+quote） |
| `scripts/main.py evidence` | Step 3 证据溯源校验（[S:]/locator+quote） |
| `scripts/main.py check` | Step 3 八段齐备/数字/引文/核对表三查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，回填 sources/uncertainties |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

schema 与字段说明见 `references/conventions.md`；逐项清单与降级见 `references/checklist.md`。
