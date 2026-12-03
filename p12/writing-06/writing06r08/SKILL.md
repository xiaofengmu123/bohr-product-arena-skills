---
name: discussion-dehedging
description: >
  在给定研究记录、完整原稿与编辑要求上，清理论文讨论稿中的冗余防御性表达：
  无据疑虑、先设立再否认的强主张、反复削弱已有发现的空泛退让；同时保住事实、
  必要科学限定、阴性结果、数据、比较对象与授权范围。每个改动以 [C:change_id]
  溯源到原稿 locator + 逐字 quote 与材料依据，产出可复核的完整修订稿、
  主要改动说明与 result.json（case_id / result.text / evidence / status /
  uncertainties / change_log）。
  适用于科研写作类"去冗余防御性表达"任务：删得准、留得住、改得可复核。
version: 1.0.0
---

# 讨论稿去冗余防御性表达（Discussion Dehedging）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"事实可追溯的讨论稿去防御引擎"：只在给定研究记录、原稿与编辑
要求内判断每一处退让是"多余"还是"必要限定"，逐处留痕，产出作者可直接复核的修订稿。

- **何时使用**：当 `/input/case.json` 的任务属于"去除稿件中的冗余防御性表达"（清理讨论稿
  中无据疑虑、先立再否的强主张、空泛退让），目标是产出完整修订稿 + 主要改动说明 + result.json。
- **不使用**：无关的通用写作/文献检索/问答任务；超出授权范围的整篇重写或事实改写。
- **相对基础 Agent 的增益**：三类冗余防御性表达分类法、边界保护清单（阴性结果/真实限制/
  数据/比较对象/授权范围）、逐改动证据映射（locator + 逐字 quote）、数字保留核对、
  状态诚实判定与坏输入降级。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务、编辑要求、output_contract、材料清单）与 `/input/task.md`；
  材料在 `/input/materials/`（研究记录、完整原稿、编辑要求，常见 .md/.txt/.json/.csv/.pdf）。
- 不假设固定文件名/键名：扫描发现并容错读取（utf-8-sig 优先，坏编码降级不崩溃）；
  单文件 >2MB 跳过并记录；PDF 需真实解析（pdftotext），失败标 `[无法解析]`，不凭文件名补内容。
- 中间产物写 `/app/work/`；最终产物写 `/app/output/`。
- 脚本只用 Python 标准库，在 `/skills/weekly-skill` 根目录下用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/revised_discussion.md`（完整修订稿）与 `/app/output/result.json`：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- `result.text`：完整修订后的讨论正文（DW01 主产物，也写入最终响应）；
  `result.revision_summary`：主要改动说明（改了哪、为什么、材料依据）；
  `result.unchanged`：原稿确已合适时为 true；
- `evidence`：逐改动证据（change_id / locator / quote_before / quote_after / kind /
  reason / material_refs / status）；
- `preserved_limits`：必须保留项（阴性结果/真实限制/数据/比较对象/授权范围/作者建议）；
- output_contract 全部字段（以 case.json 为准；缺值给 null/[]，不改名不删键）；
- `status`（complete|partial|insufficient_evidence|input_error|failed，诚实）；
- `sources` / `uncertainties` / `pending_human` / `change_log`（ts/step/note）。
完整 schema 见 `references/conventions.md`；评分维度逐条映射见 `references/checklist.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial/insufficient_evidence/input_error）。空输入自动降级，不崩溃。

- **Step 1 材料索引与候选扫描**（3–15 分钟，约 10–20 次请求）
  逐材料抽取：数值/单位/样本量/比较对象/阴性结果/真实限制/作者建议，写回
  `material_index.json` 的 `claims`（每条含 locator + 逐字 quote）。定位原稿路径后执行
  `python3 scripts/main.py scan --draft <原稿路径> --work /app/work`，得到防御性表达
  候选清单（仅提示，不自动删改）。记录 `conflicts` 与 `gaps`；quote 取不到标 `[无法解析]`。

- **Step 2 分类处置与改写**（15–30 分钟，约 15–25 次请求）
  按三类冗余表达逐个判定：删除（`remove_hedge`）/改写（`rephrase`）/确认必要限定（`keep_limit`）/
  原稿已合适（`keep_as_is`）/恢复误删（`restore`）。写 `/app/output/revised_discussion.md`
  与 `result.revision_summary`；每个改动填 evidence，必要限定填 preserved_limits；
  缺项标 `[待确认]`，不硬填。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --result /app/output/result.json --draft
  /app/output/revised_discussion.md --work /app/work`，再执行 `check`（同参）。修正：
  悬空 quote、保留项未落稿、数字缺失、状态过强、留痕不全。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并证据报告，自动回填 sources/uncertainties 并按证据诚实判定 status；手工补
  pending_human 与 limitations；把完整修订稿并入最终响应；留 5–10 分钟余量。最终执行
  `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainties/pending_human/change_log
- [ ] 三类冗余防御性表达已定位并逐处处置，无"一刀切删否定词"，原稿合适处保留
- [ ] 阴性结果/真实限制/数据/比较对象/授权范围登记 preserved_limits，未被误删
- [ ] 每处改动有 locator + 逐字 quote_before/quote_after + reason + material_refs，quote 能在原稿逐字找到
- [ ] 数字保留核对通过：原稿数字全部在修订稿或已说明删除依据
- [ ] 修订稿为完整可编辑正文，非提纲/建议；主要改动说明让作者可复核
- [ ] 摘要/正文与图注、方法与步骤无未说明冲突；待核清单已输出
- [ ] change_log 从骨架到成稿每次改动留痕；状态诚实，不虚标 complete
- [ ] 未确认/冲突/缺软件/缺数据已写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具，失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 材料缺失原稿/编辑要求：按可用部分产出 partial，缺口写 uncertainties/pending_human。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 授权范围不明确：默认只改"多余防御性表达"，其余文本不改；疑点写 pending_human。
- 稿件超长/格式不认识：按可用部分产出 partial，说明未处理部分及原因。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 errors/degradations。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写 `insufficient_evidence`/`input_error`。
- 无法判断该处是否多余：宁可 keep_as_is 并记录，不无据删改。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py scan` | Step 1 防御性表达候选扫描（仅提示） |
| `scripts/main.py evidence` | Step 3 逐字 quote 与保留项校验 |
| `scripts/main.py check` | Step 3 契约/数字/限定/状态/留痕检查 |
| `scripts/main.py merge` | Step 4 合并报告，自动回填并诚实判状态 |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
