---
name: defensive-expression-editor
description: >
  科研写作改稿：清除论文讨论/结果段中“无据疑虑、强主张自否、空泛退让”三类冗余
  防御性表达，做最小必要修改；以受保护清单守住数据、比较对象、阴性结果、真实限制
  与授权范围。每个改动带逐字 quote_before/quote_after 与材料依据（locator + 逐字
  quote），判定存疑时保守默认保留并写入 uncertainties，缺数据/缺软件显式标
  limitations，不编造。适用于“删去多余退让、留下必要限定”的论文改稿任务。
version: 2.1.0
---

# 防御性表达定向改稿（defensive-expression editor）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“最小必要、事实可溯、边界受保护”的科研改稿引擎。

- **何时使用**：`/input/case.json` 的任务属于“去除冗余防御性表达 / 清理无据退让”的
  论文讨论改稿，且目标是产出完整修订稿 + 改动说明。
- **不适用**：从零写作、纯文献检索、与改稿无关任务；此时回退通用流程。
- **相对基础 Agent 的增益**：三分类法、受保护清单、逐字证据链、保守默认（存疑保留）、
  显式 limitations/uncertainties。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、output_contract、材料清单、编辑要求）与
  `/input/task.md`（题面与评分/运行约定）；科研材料在 `/input/materials/`（或在
  `/input/` 下），按材料原文字符串为准，不凭文件名/领域标签补造数据。
- PDF 用 `pdftotext`/渲染/OCR 解析，图片表格用渲染/OCR；失败标 `[无法解析]`。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用
  相对路径 `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`（顶层 `case_id` + `result.text` + `evidence` +
`status` + `uncertainties` + 附加字段）与 `/app/output/manuscript.md`（完整修订讨论
正文，可编辑）。完整 schema 见 `references/conventions.md`。

- `case_id`：case.json 的 `id`/`case_id`，缺省用文件名；
- `result.text`：完整修订讨论正文（与 manuscript.md 去标记后一致），这是 DW01/DW02
  主产物；**最终响应也要输出这份完整正文**；
- `evidence`：`changes`（每条含 type/locator/quote_before/quote_after/reason/
  material_locator/material_quote）+ `protected` + `sources`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，诚实标注；
- `uncertainties` / `uncertainty`：存疑、冲突、缺失、需人工确认项（等价别名）；
- `pending_human` / `limitations` / `errors` / `degradations` / `change_log`：见 conventions.md。

## 4. 核心方法

### 4.1 冗余防御性表达三分类（删除对象）

- **D1 无据疑虑**：材料未报告的风险/混杂，如“无法排除所有混杂因素”而记录未提混杂。
- **D2 强主张自否**：先立过度主张再否定，如“或许普遍适用，但本研究只针对……”。
- **D3 空泛退让**：无具体依据的反复削弱，如“可能只是偶然”“尚需更多研究”（且无下一步）。

### 4.2 受保护清单（绝不删除）

数据/数值/单位/样本量/统计量与显著性；比较对象/对照/基线；阴性结果及其原文表述；
非随机设计等真实设计限制；研究明确报告的限制；作者具体后续建议；题面授权范围外文本。

### 4.3 判定规则（删留唯一依据 = 材料是否支持）

1. 材料报告了该限定（设计特征/阴性结果/明确限制）→ **保留**，可精简但保留事实。
2. 材料未报告、或该疑虑与材料证据强度矛盾 → **删除**或改为与证据强度一致的表述。
3. 原文已合适 → **保持原样**（最小修改；改字数和删除量不构成质量）。
4. 存疑（分不清冗余还是必要）→ **保守默认：保留**，标 `[待确认]` 写入 `uncertainties`。

## 5. 执行流程（预算 900 秒 / 64 请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）。空输入自动降级 `insufficient_evidence`，坏 JSON 降级 `input_error`。

- **Step 1 材料索引与受保护清单**（3–15 分钟，约 10–20 次请求）
  逐材料读取，在 `material_index.json` 里标出 `original_manuscript_id`（原稿文件）；
  抽取数值/比较对象/阴性结果/限制/后续建议，写入 `claims`（每条 `locator` + 逐字
  `quote`）与 `protected`（每条再加唯一 `key_tokens` 供自动核对）；记录 `conflicts`/`gaps`。

- **Step 2 逐句分类与最小修改**（15–30 分钟，约 15–25 次请求）
  按 4.1/4.2 逐句分类，只改问题句，不重写全文；写 `/app/output/manuscript.md`（含
  `[A:id]`/`[S:id]`/`[Q:id]` 内部标记）与 `/app/work/changes.json`（逐字依据）；把
  去标记后的修订正文填入 `result.json` 的 `result.text`，并写可读的 `changes.md`。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `evidence` 与 `check`：
  `python3 scripts/main.py evidence --draft /app/output/manuscript.md --index /app/work/material_index.json --work /app/work`
  `python3 scripts/main.py check --draft /app/output/manuscript.md --index /app/work/material_index.json --result /app/output/result.json --work /app/work`
  按报告修正悬空标记、缺 locator/quote、受保护要素丢失、`[待确认]` 未入 uncertainties。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把 evidence/check 报告合并回 result.json（回填 sources/uncertainty/limitations，
  无悬空、无受保护要素丢失且 `result.text` 非空时状态升 `complete`）；补
  `pending_human`；渲染预览；跑 `python3 scripts/selftest.py` 通过后交付；留 5–10 分钟余量。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + result.text + evidence + status + uncertainties + change_log
- [ ] 稿件是完整可编辑讨论稿，不是提纲/建议/素材堆叠
- [ ] 三分类 D1/D2/D3 全覆盖；只删问题句；改后无残留无据退让
- [ ] 受保护清单完整，每个 key_token 仍在修订稿中；非随机设计/阴性结果/真实限制/后续建议未删
- [ ] 每条改动有 locator + 逐字 quote；quote_before 可在原稿逐字定位；无悬空标记
- [ ] 存疑条目走保守默认（保留 + `[待确认]`），未无据删除必要边界
- [ ] 改动留痕（change_log），来源可回溯（sha256/路径/parse_status）
- [ ] 未确认/冲突/缺软件/缺数据如实写入 uncertainties/pending_human/limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补写内容。
- 材料缺数值/缺报告：该处写 `[缺失]`，进 `uncertainties`，不硬填。
- 材料间冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 存疑退让/限定：保守默认保留 + `[待确认]`，绝不无据删除必要边界。
- 材料超长/格式不认识：按可用部分产出 `partial`，`limitations` 说明未处理部分。
- 脚本运行失败：保留已落盘骨架，手工补字段，失败原因如实写 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引（含 PDF 抽取） |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator + 逐字 quote） |
| `scripts/main.py check` | Step 3 受保护清单 + 待确认标记一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，自动结算 status |
| `scripts/selftest.py` | 最小夹具自检（正常全流程 + 空输入 + 坏 JSON），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与分类法）、`references/checklist.md`（清单与降级）。
