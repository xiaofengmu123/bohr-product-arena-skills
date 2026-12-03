---
name: defense-revision
description: >
  科研写作中去除稿件"冗余防御性表达"的修订 Skill：对照研究记录与编辑要求逐句审计
  无据疑虑、先立后否的强主张与空泛退让并做最小必要修改，同时锁定必要科学限定、阴性结果、
  真实限制与授权范围；每处改动以 [C:change_id]、每处保留以 [P:keep_id] 溯源到材料
  locator + 逐字 quote，交付完整修订稿、改动说明与可复核 result.json。
  适用于"删退让、保边界"类讨论稿修订任务；缺材料/坏输入时诚实降级，绝不编造。
version: 1.0.0
---

# 去除冗余防御性表达（defense-revision）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"删退让、保边界"的事实可追溯修订引擎：只依据 `/input` 提供的研究记录、
完整原稿与编辑要求做最小必要修改，交付完整修订稿、主要改动说明及材料依据，可逐条复核。

- **何时使用**：任务要求"清理成稿中无据疑虑与空泛退让、保留必要限定与授权范围"时触发。
- **不使用**：凭空写论文、纯文献检索、无材料改写、与科研写作修订无关的通用问答。
- **相对无 Skill 基线的增益**：逐句审计分类、边界锁定清单、改动-证据双向对齐、
  缺项显式标注、先落盘后增量、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明与 output_contract）、`/input/task.md`（题面与评分约定）
  与 `/input/materials/`（研究记录、完整原稿、编辑要求；也可能在 `/input` 根或 `cases/` 下）。
- 不假设固定文件名/键名：扫描发现 `case*.json`、`task.md` 与材料文件；文本按 `utf-8-sig` 读取并
  逐级降级编码；单文件 >2MB 跳过并记录；PDF 尽力用 `pdftotext` 解析，失败标 `[无法解析]`。
- 中间产物写 `/app/work/`；最终修订稿与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全字段 + 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`/`challenge_id`，缺省取文件名；
- output_contract 字段：`result.text`（完整修订后的讨论正文，字符串）、`evidence`（改动/保留溯源数组）、
  `status`、`uncertainties`；题目未定义契约时按此默认；
- 附加：`sources`、`uncertainty`（与 `uncertainties` 同步的别名）、`pending_human`、
  `change_log`、`errors`、`degradations`、`runtime`。

主产物另写 `/app/output/revision.md`（可编辑 Markdown），含三个固定章节：
**`## 修订稿`**（完整修订正文，干净无内联标记）、**`## 主要改动说明`**（表格列
编号/类别/原文/改后/理由/依据，编号处挂 `[C:change_id]`）、**`## 保留说明`**（哪些必要限定、
阴性结果、真实限制与授权范围被保留及原因，挂 `[P:keep_id]`）。`result.text` 与修订稿正文一致。
完整 schema 见 `references/conventions.md`。

## 4. 核心方法：逐句审计与边界锁定

对讨论稿逐句打标签，决定 KEEP / REVISE / PRESERVE / CHECK：

- **REVISE（删或收紧）**：无据疑虑（材料未报告的干扰因素、"可能/或许"堆叠、让读者继续存疑）；
  先立后否的强主张（先扩到"所有情况"再郑重否认）；空泛退让（反复削弱已有发现）。
  改成材料支撑的范围，不补写新事实。
- **PRESERVE（绝不因"是退让"就删）**：非随机设计、阴性结果、研究明确报告的限制、作者后续建议、
  忠实翻译、授权/锁定范围外的原文。改动说明中标注保留原因。
- **KEEP**：有据的数据、比较对象、真实限制，原样保留；对照材料确认已合适时可整稿保持原样。
- **CHECK**：拿不准时标 `[待确认]`，写入 uncertainties，宁可保留不擅自删。

**最小必要修改**：只在确有必要处改，保持原稿语气、术语、图表编号与引用；不追求删除字数；
同根因只记一次。每处改动记 `[C:change_id]`，每处保留记 `[P:keep_id]`，并写入
`/app/work/evidence.json`（change_id、kind、original、revised、reason、locator、quote）。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/contract_meta.json`、`material_index.json` 与 `/app/output/result.json`
  （status=partial，result.text 为空）。空输入降级 `insufficient_evidence`，坏 JSON 降级 `input_error`。

- **Step 1 材料索引与证据抽取**（3–12 分钟，约 8–15 次请求）
  逐材料读取，抽取关键数据、比较对象、样本量、阴性结果、明确报告的限制、作者建议与授权范围，
  写回 `material_index.json` 的 `claims`（每条含 locator + 逐字 quote）；记录 `conflicts` 与 `gaps`。
  quote 必须是材料原文字串，取不到标 `[无法解析]`。

- **Step 2 逐句审计与修订**（12–25 分钟，约 12–20 次请求）
  按第 4 节四类标签逐句处理；写 `/app/output/revision.md` 与 `result.text`；改动/保留写入
  `evidence.json`；拿不准处标 `[待确认]`，不硬填。

- **Step 3 证据与一致性复核**（25–38 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --draft /app/output/revision.md
  --index /app/work/material_index.json --work /app/work`，再执行
  `python3 scripts/main.py check --draft /app/output/revision.md
  --index /app/work/material_index.json --result /app/output/result.json --work /app/work`，
  按报告修正悬空标记、缺 locator/quote、未覆盖的 `[待确认]`、编号冲突。

- **Step 4 收口**（38–48 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告并诚实定状态（无悬空、无缺 trace、result.text 已产出时才 `complete`）；
  补 `pending_human` 与 limitations；留 5–10 分钟余量。最终
  `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainties/change_log `[脚本 check]`
- [ ] result.text 是完整修订正文，非提纲/建议/素材堆叠；修订稿三个章节齐备 `[脚本 check]`
- [ ] 每处改动有 original→revised + 理由类别 + locator + 逐字 quote，quote 来自材料原文 `[脚本 evidence]`
- [ ] 每处保留有 [P:keep_id] 与保留原因；无悬空 [C:]/[P:] 标记 `[脚本 evidence]`
- [ ] 数据、比较对象、阴性结果、真实限制、作者建议、授权范围与材料一致，无擅自补写
- [ ] 删除项只针对无据疑虑/先立后否/空泛退让；非随机设计等必要边界未被误删
- [ ] uncertainties 覆盖全部 [待确认]/[无法解析]/[冲突待确认] 标记 `[脚本 check]`
- [ ] change_log 从骨架到成稿留痕；缺材料/坏输入已如实写 limitations，未编造
- [ ] status 与实际完成度一致：有缺项用 partial，不虚标 complete `[脚本 check]`

完整清单（含逐项处置动作）见 `references/checklist.md`。

## 7. 降级策略（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| 空输入目录 | 写合法 result.json，status=`insufficient_evidence`，列出缺口，退出码 0 |
| 坏 JSON / 坏编码 | 记录到 errors/degradations，继续处理其余材料，status=`input_error`，不崩溃 |
| PDF/表格解析失败 | 该材料标 `[无法解析]`，不凭文件名/领域标签补内容 |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 原稿已合适 / 授权范围外 | 保持原样或保留，改动说明注明"保持/保留"及依据，不强行改写 |
| 材料超长 / 超大文件 | 跳过或截断并记录；按可用部分产出 partial，说明未处理部分 |
| 脚本写盘失败 | 保留已落盘骨架，手工补字段，失败原因如实写入 errors |

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（含材料索引、contract_meta） |
| `scripts/main.py evidence` | Step 3 证据溯源校验（标记↔记录、locator+quote） |
| `scripts/main.py check` | Step 3 修订稿/result/uncertainty/状态诚实度三查 |
| `scripts/main.py merge` | Step 4 合并报告并诚实定状态 |
| `scripts/main.py selfcheck` | 空输入/坏 JSON/正常流程最小夹具自检，退出码 0 通过 |
| `scripts/selftest.py` | 同 selfcheck 的独立入口 |

详见 `references/conventions.md`（schema 与标记规范）、`references/checklist.md`（清单与降级）。
