---
name: fidelity-rewriting
description: >
  在给定科研原稿（Word）上，对已圈定编号句段（E01–E08 等）做保真改写：只改指定段落，
  去 AI 式套话、重复、机械结构与拔高，同时逐段锁定事实、术语、比较基准、论断力度、
  引文落点与证据关系。每个数值/术语/结论强度以 [S:claim_id] 溯源到原文逐字 quote，
  每段交付可直接替换的改写稿 + 保真核对表，缺项显式标注，产出 result.json 供复核。
  适用于科研写作保真改写类任务：改得好、保得全、对得上、核得清。
version: 2.0.0
---

# 科研保真改写（fidelity rewriting）

## 1. 角色与何时使用

本 Skill 把模型约束为"保真改写引擎"：问题不在判断"改不改"，而在把已圈定句段改得真正更好，
且不丢原文任何事实、条件、引文落点、证据关系与论断力度。

- **何时使用**：`/input/case.json` 的任务是对科研 Word 原稿中编号句段（E01–E08/E09）做
  保真改写，交付逐段可替换成稿 + 保真核对表。
- **不使用**：无材料凭空写作、纯文献检索、非写作任务。
- **核心增益**：论断力度锁定（corr≠causal、plan≠fact）、数字/引文漂移审计、locator+逐字
  quote 溯源、范围锁定（只改编号段）、时间预算分阶段早落盘。

## 2. 输入契约

- 读取 `/input/case.json`（任务说明、材料、`output_contract`、`id`/`case_id`）与 `/input/task.md`。
- 材料可能为 docx 路径、docx base64 或纯文本，位于 `/input/` 或 `/input/materials/`；DOCX 用
  纯标准库解析（zipfile+xml），提取段落、黄色高亮与 E 编号，**不依据文件名或标签补内容**。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 脚本只用标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`：`case_id` + output_contract 全字段 + 固定附加字段。
output_contract 以 case.json 为准（本题统一字段为 `result`/`evidence`/`uncertainties`），未知键
原样保留、缺值给 `null`/`[]`。附加字段：

- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每段 passage_id + locator + 原文 quote；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `errors` / `degradations` / `runtime` / `change_log`。

主产物 `/app/output/rewrites.md`：每段"原文/诊断/改写/理由/力度/范围/待复核"七字段；
每个事实性断言挂 `[S:claim_id]`、每条引用挂 `[C:key]`，文末"证据映射"与"参考文献"定义。
完整 schema 见 `references/conventions.md`。

## 4. 保真改写方法（核心）

### 4.1 先诊断，再动手（对应 R3/S1）

每段先判定 AI 式问题类型，写进"诊断"：`套话`（值得注意的是/需要指出/不可忽视/重要意义）、
`重复`（同义重报、趋势重报）、`机械结构`（首先/其次/综上模板化）、`拔高`（极大/显著/前所未有，
超出材料支持）、`套式解释`（万能机制话术与证据不匹配）、`抽象名词堆叠`（性能的优化与提升）。

### 4.2 四条锁（对应 R1/R2，重大错误红线）

1. **事实锁**：研究状态、对象、数据、比较基准、术语、方法步骤、方向逐项保留；
2. **力度锁**：认识论状态不变——计划=计划、示例=示例、观测=观测、解释=解释；
3. **引文锁**：引文标记、归属、落点不变，不移动、不增删；
4. **范围锁**：只改编号段，未编号段落逐字不动。

改写中每个数值/术语/结论强度挂 `[S:claim_id]`，并把"原文→改写"的力度对写进"力度"行
（如 `corr→corr; plan→plan`，力度码见 conventions.md §4）。**corr→causal、plan→fact、
hyp→fact、引文移位、有限发现→普遍结论均为重大保真错误，脚本与评审都会抓。**

### 4.3 压缩与重组（对应 R3）

删套话不丢限定与落点；合并重复但区分"必要复现"；抽象表态落为具体命题（"具有重要意义"→
具体作用与范围）；拆长句、重排信息、让动词承担语义；术语与语气适配原文体裁。

## 5. 执行流程（预算 900 秒 / 64 次请求，单次 ≤16384 token）

**硬规则：前 3 分钟必须先落盘 result.json 骨架 + 材料索引 + 预算，之后只做增量改进；任何阶段
不得编造数据。** 每个案例独立 900s/64 请求；若平台三案例共享预算，立即切最低保真模式（见 §6）。

| 阶段 | 时间窗 | 请求 | 输入 → 输出 | 门槛 |
|-|-|-|-|-|
| P0 读取落盘 | 0–3 min | ≤8 | 读 case.json/task.md；跑 `init`；产出 result.json 骨架、material_index.json、budget.json | E01–E08 全部定位 |
| P1 诊断 | 3–6 min | ≤10 | 逐段判问题类型、抽事实/力度/引文清单，写回 material_index | 每段有诊断 |
| P2 改写 | 6–11 min | ≤28 | 写 rewrites.md 八段 + 证据映射 + 参考文献 | 八段齐全 |
| P3 复核 | 11–14 min | ≤12 | 跑 `evidence`、`check`，逐条处置悬空/漂移 | 无悬空、无力度违规 |
| P4 收口 | 14–15 min | ≤6 | 跑 `merge`、补 pending_human、`selfcheck` | 自检通过 |

各阶段衔接要点：

- **P0（必做，3 分钟内）**：`python3 scripts/main.py init --input /input --output /app/output --work /app/work`。
  空输入/坏 JSON 时脚本自动写 `insufficient_evidence`/`input_error`，不崩溃。
- **P1**：以 material_index 的 targets（passage_id + text + highlighted 高亮串）为准，逐段记录
  "事实清单、力度码、引文键、否定范围、限定词"；目标段边界存疑写入 gaps。
- **P2**：严格按 conventions.md §3 格式写 rewrites.md；只改编号段；每个 [S:] 在"证据映射"有
  locator + 逐字 quote（取不到标 `[无法解析]`）。
- **P3**：`evidence`（悬空/缺 locator/quote 非原文子串）→ `check`（缺段、数字/引文漂移、力度违规）
  逐条复核；无依据的"新增数字/引文"必须删除，有依据的等义改写写入"待复核"。
- **P4**：`merge` 合并报告并自动提升 status（complete 当且仅当无悬空、无漂移、无力度违规、八段齐全）；
  手工补 pending_human 与 uncertainties；`python3 scripts/selftest.py` 通过后交付。

**收口时 `merge` 会用 budget.json 回填 runtime（elapsed/over_budget），时间超限会在 change_log 如实记录。**

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] rewrites.md 是八段可替换成稿（七字段齐全），不是提纲/批注/素材堆叠
- [ ] 每个数值/单位/样本量/术语挂 [S:]，"证据映射"有 locator + 逐字 quote，quote 是原文子串
- [ ] "力度"行每对左→右一致，无 corr→causal、plan→fact、hyp→fact
- [ ] 每条 [C:key] 文末定义且支撑所在句，无装饰性、无移位；无 citation_added/dropped
- [ ] 只改编号段，未编号段落逐字不动；缺项显式标注
- [ ] change_log 从 P0 到 P4 留痕；uncertainty 覆盖全部 [待确认]/[缺失]/[冲突待确认]/[无法解析]
- [ ] 脚本 `evidence`/`check`/`selfcheck` 全部通过

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验 `scripts/selftest.py`。

## 7. 降级策略

- **缺 DOCX 解析/高亮**：用可用工具；失败标 `[无法解析]`/`[未识别]`，不凭文件名/标签补内容。
- **纯文本材料**：按空行/换行切段后定位 E 编号，照常改写。
- **文献取不到全文**：仅用给定元数据，缺失字段写 `unknown`，不杜撰 DOI。
- **材料冲突**：并列各方 + 来源，标 `[冲突待确认]`；取舍时显式声明依据。
- **数字等义改写告警**：在"待复核"说明，保留原数值语义；无依据"新增"必须删除。
- **目标段边界不清/超长/格式不认识**：按可用部分产出 `partial`，写 limitations。
- **脚本失败**：保留已落盘骨架，手工补字段，原因如实写 `errors`。
- **输入为空/坏 JSON/坏编码**：脚本不崩溃，写 `insufficient_evidence`/`input_error`。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | P0 骨架落盘 + 材料索引 + 预算 |
| `scripts/main.py evidence` | P3 证据溯源校验（locator+quote） |
| `scripts/main.py check` | P3 缺段/数字/引文/力度审计 |
| `scripts/main.py merge` | P4 合并报告、回填 sources/uncertainty/runtime、提升 status |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

详见 `references/conventions.md`（schema、力度码、格式）、`references/checklist.md`（清单与降级）。
