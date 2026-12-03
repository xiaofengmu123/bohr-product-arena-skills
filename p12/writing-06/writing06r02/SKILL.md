---
name: remove-redundant-defensive-expression
description: >
  在给定研究记录、完整原稿与编辑要求上，清理稿件讨论中的冗余防御性表达（无据疑虑、先设强主张再否认、
  反复削弱已有发现的空泛退让），同时严格保留必要限定、阴性结果、非随机设计与授权范围。每个改动以
  locator + 逐字 quote 溯源到材料，产出完整修订稿、主要改动说明与材料依据，可逐条复核、可增量改进、诚实降级。
version: 1.0.0
---

# 去除稿件冗余防御性表达（evidence-grounded de-hedging）

## 1. 角色与何时使用

本 Skill 把模型约束为「证据支撑的退让清理器」：只依据给定研究记录、完整原稿与编辑要求做最小必要修改，
清理无据疑虑与空泛退让，同时保护必要限定。核心保证：**每个改动都指向材料中的 locator + 逐字 quote，
不删除任何必要科学限定、阴性结果、忠实翻译或授权范围外文本，不因删改字数取酬。**

- 何时使用：`/input/case.json` 的任务是清理/修订稿件讨论中的冗余防御性表达时触发。
- 不使用：改写语气/风格润色、补写新结论、无材料凭空写作、与退让清理无关的通用任务。
- 相对基础 Agent 的增益：三类冗余模式识别、必要限定保护清单、最小修改判定流程、改动证据映射、自检。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与 `/input/task.md`。
- 材料可能在 `/input/` 或 `/input/materials/`；逐材料真实读取（UTF-8/BOM/坏编码容错），PDF 用 `pdftotext` 解析，
  **不依据文件名或领域标签补造内容**。
- 单文件 ≤2MB；超限跳过并在 `degradations` 记录。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段（原样回填键，缺值给 null/[]）
+ 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- `result.text`：**完整修订后的讨论正文**（不含提纲/建议/素材堆叠），另有 `result.revision_notes` 为改后说明；
- `evidence`：每条改动的材料依据（`change_id`、`classification`、`locator`、`original_quote`、`revised`、`basis_quote`、`rationale`）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `sources`：材料位置与逐字引用的汇总；
- `change_log`：每次改动的 ts/step/note。

主修订稿另写 `/app/output/manuscript.md`（可编辑，保留原稿章节层级与图表/引用格式）。最终模型响应须包含完整
修订后的讨论正文（与 `result.text` 一致），作为 DW01 主产物；`result.json` 为 DW02。完整 schema 见
`references/decision-rules.md`。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟先落盘 result.json 骨架（status=partial）与材料索引，之后只做增量改进；任何阶段不编造数据。**

| 步骤 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 分钟 | 4–8 | 读 case.json/task.md；`python3 scripts/main.py init` 落盘 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`（partial） |
| 1 材料索引与保护清单 | 3–15 分钟 | 10–20 | 逐材料抽取研究事实、数值、编辑要求、授权范围；写入 index 的 claims/protect_list（每条 locator + 逐字 quote），记录 conflicts/gaps |
| 2 最小修改 | 15–30 分钟 | 15–25 | 按第 5 节规则逐句判定，产出完整修订稿 manuscript.md 与 result.text，每处改动挂 change_id 与依据 |
| 3 证据与一致性复核 | 30–40 分钟 | 8–12 | `python3 scripts/main.py evidence` + `check`；修悬空引用、缺 locator/quote、误删保护项 |
| 4 收口 | 40–50 分钟 | 5–8 | `python3 scripts/main.py merge` 回填 sources/uncertainties，status 仅当无悬空、无误删、result.text 已产出时升 complete；留 5–10 分钟余量，跑 `selftest.py` 后交付 |

## 5. 判定规则与保护清单（核心）

### 5.1 三类冗余防御性表达

- **T1 无据疑虑**：材料未报告的干扰因素/疑虑（「可能受…影响」「不能排除…」「读者应继续存疑」）。
  处置：删除；确有材料明确报告的限制时，改为仅陈述该具体限制。
- **T2 先设强主张再否认**：先过度概括（「适用于所有」「必然」「all/always」）再郑重否认（「但不能简单推广」）。
  处置：删除过度概括与否认，把发现按材料支持的实际范围陈述一次；若范围限定是材料报告的，只保留该限定。
- **T3 空泛退让**：反复用「可能/或许/尚需进一步研究/结果应谨慎解读」削弱已有发现，且未指向具体限制。
  处置：材料已支持时删除空泛退让；确有具体限制时一次性写实，不重复。

### 5.2 必要限定保护清单（命中即保留，不得删）

1. 材料明确报告的限制；2. 阴性结果/无差异结果；3. 非随机设计等设计性限定；4. 数据、比较对象、样本量、单位、显著性数值；
5. 忠实翻译（与源文含义一致，不因「润色」改变）；6. 授权范围外保留文本（编辑要求未授权改动的部分）。

### 5.3 逐句判定流程（最小必要修改）

1. 定位并逐字摘录候选句；2. 判定是否属 T1/T2/T3；3. 保护清单检查，命中则保留不改；4. 材料核查（研究记录/原稿/编辑要求）；
5. 有据且必要 → 保留或精简为具体限定；无据 → 删除；6. 只改必要处，其余文字不动，不以字数/删除量为目标；
7. 记录 evidence：`change_id`、`classification`、`locator`、`original_quote`、`revised`、`basis_quote`、`rationale`。

## 6. 自检清单（对应评分维度）

- [ ] result.json 合法 JSON，含 case_id + output_contract 全字段 + status/sources/uncertainties/pending_human/change_log
- [ ] result.text 是完整修订稿，非提纲/建议/素材堆叠；manuscript.md 可编辑
- [ ] 三类冗余模式已处理；保护清单 6 项无一被误删（含阴性结果/非随机设计/真实限制/数据）
- [ ] 每处改动有 locator + 逐字 quote + 材料依据；无悬空 `[S:]` 标记
- [ ] 摘要与正文、改动说明与原文、数据/单位/样本量一致；冲突已并列来源
- [ ] change_log 记录从骨架到成稿的每次改动；uncertainties 覆盖全部 `[待确认]/[缺失]/[冲突]`
- [ ] 状态诚实：有缺项写 partial；缺软件/缺数据如实写入 degradations/limitations，不编造

## 7. 降级策略

| 情况 | 处置 |
|-|-|
| PDF/图片解析失败 | 用可用工具，失败标 `[无法解析]`，不凭文件名补内容 |
| 材料缺原稿/编辑要求 | 无原稿→`insufficient_evidence`；缺编辑要求→仅做保守清理并标 limitations |
| 材料冲突 | 并列各方+来源，标 `[冲突待确认]` |
| 超长/格式不认识 | 按可用部分产出 partial，说明未处理部分 |
| 脚本失败 | 保留已落盘骨架，手工补字段，失败原因记 `errors` |
| 空输入/坏 JSON | 不崩溃，写 `insufficient_evidence`/`input_error` |

## 8. 脚本调用（相对路径）

| 脚本 | 用途 |
|-|-|
| `python3 scripts/main.py init --input /input --output /app/output --work /app/work` | 前 3 分钟骨架落盘 |
| `python3 scripts/main.py evidence --result /app/output/result.json --index /app/work/material_index.json --work /app/work` | 证据溯源校验 |
| `python3 scripts/main.py check --result /app/output/result.json --index /app/work/material_index.json --work /app/work` | 一致性/保护清单检查 |
| `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` | 合并报告回 result.json |
| `python3 scripts/main.py selfcheck` 或 `python3 scripts/selftest.py` | 最小夹具自检，退出码 0 通过 |

详细判定与示例见 `references/decision-rules.md`，清单见 `references/checklist.md`。
