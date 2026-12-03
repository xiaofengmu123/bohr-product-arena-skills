---
name: faithful-scientific-rewrite
description: >
  对科研稿件中已圈定（编号/高亮）的句段做保真改写：只改圈定范围，重组句内信息、
  压缩无效重复、把抽象表态落到具体命题，同时逐字保留事实、条件、数值、引文落点、
  证据关系与论断力度。每段产出可直接替换的成稿与保真核对表，逐条以 [S:target_id]
  溯源到原稿 locator 与逐字 quote；未编号段落与锁定段一律不动。适用于“改得更好且
  绝不失真”的科研写作任务。
version: 1.0.0
---

# 保真改写（faithful scientific rewrite）

## 1. 角色与何时使用
本 Skill 把通用模型约束为“保真改写引擎”：在题目已圈定的编辑目标内改善表达，且不改变原文的研究含义。它产出可替换段落 + 保真核对表，而不是改写建议或套话删除清单。
- 何时使用：`/input/case.json` 的任务要求对科研稿件中编号/高亮的句段做改写，需交付逐段可替换稿与保真核对表时触发。
- 不使用：凭空写作、只做总结/问答、未圈定范围的全文重写、翻译任务。
- 相对基础 Agent 的增益：目标定位、原稿逐字索引、数字/引文/锁定段确定性校验、八大保真守卫、逐段核对表与诚实状态。

## 2. 输入契约
- 运行时读取 `/input/case.json`（任务、output_contract、材料清单与逐案编辑要求）与 `/input/task.md`（题面、评分与统一输出字段）。
- 科研材料为 Word 原稿（`.docx`），可能位于 `/input/` 或 `/input/materials/` 子目录；docx 用 `scripts/main.py index` 真实解析段落与高亮，不凭文件名/领域标签补写内容。案例逐案说明（编辑目标、锁定段、编号映射）从 `/input` 下 json/md/txt 读取。
- 中间产物写 `/app/work/`；最终产物写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下以相对路径调用 `scripts/main.py`，路径以命令行参数传入。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层键 = case_id + output_contract 全字段 + 附加字段。题目统一字段为 `case_id`、`result`、`evidence`、`status`、`uncertainties`；附加字段为 `sources`、`pending_human`、`change_log`、`errors`、`degradations`、`runtime`（完整 schema 见 `references/checklist.md`）。
- `case_id`：固定案例编号（C01/C02/C03），取 case.json 或材料文件名推断；
- `result`：主结果，含 `deliverable` 路径与 `targets[]`（逐段改写单元）；
- `evidence`：逐条来源/定位/依据/差异记录；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties`：未报告、冲突、权限与适用边界；`pending_human`：需人工确认项；
- `change_log`：每次改动的 ts/step/note。
主稿为可编辑 Markdown 写 `/app/output/rewrite.md`：每个目标段给出「原文 / 诊断 / 改写稿 / 保真核对表」，改写稿可直接粘贴替换。目标段以 `[S:E01]` 标记，未编号段落不出现改写内容。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求；单次 ≤16384 token）
**硬规则：前 3 分钟内先落盘一版 partial 结果骨架与材料索引，之后只做增量改进；任何阶段不得编造事实、数值、引文或锁定文本。**
- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）读 `/input/case.json` 与 `/input/task.md`；执行 `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，落盘 `/app/output/result.json`（status=partial）与 `/app/work/contract_meta.json`；空输入自动降级 `insufficient_evidence`，坏 JSON 标 `input_error`，不崩溃。
- **Step 1 定位与索引**（3–10 分钟，约 8–12 次请求）执行 `python3 scripts/main.py index --input /input --work /app/work` 解析 docx 段落与高亮，定位 E01–E0X，写 `/app/work/material_index.json`（逐段 locator + 逐字 quote + highlighted 标记）；读取逐案编辑要求，标出锁定段与编号映射，记录 conflicts/gaps。
- **Step 2 逐段改写与核对**（10–25 分钟，约 15–22 次请求）仅改圈定段：先诊断 AI 式问题（套话/趋势重报/机械结构/拔高），再重排句内信息、压缩无效重复、把抽象表态落到具体命题；写 `/app/output/rewrite.md` 与 result.json 的 `targets[]`；每个目标段填 `diagnosis`、`replacement_text`、`fidelity_check`（八大守卫）与 `locked_segments`；缺证据标 `[待确认]`，不硬填。
- **Step 3 保真与一致性复核**（25–38 分钟，约 8–12 次请求）执行 `python3 scripts/main.py fidelity --result ... --index ... --work ...` 校验数字/引文/锁定段/守卫；再执行 `python3 scripts/main.py check ...` 校验字段、状态、目标是否齐全且对应索引；按报告修正，不通过不标 complete。
- **Step 4 收口**（38–48 分钟，约 4–8 次请求）执行 `python3 scripts/main.py merge ...` 合并报告回 result.json（自动回填 sources/uncertainties/pending_human/change_log，无悬空、无缺口且产物齐全才升 complete）；手工补 pending_human 与 limitations；执行 `python3 scripts/selftest.py` 通过后交付，留 5–10 分钟余量。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 保真守卫（对应 R1/R2，逐段核对表必填）
1) 研究状态与对象 2) 数据及比较基准 3) 术语与定义 4) 方法步骤与方向 5) 引文与归属 6) 共同前提与否定范围 7) 观测/解释/方案/示例区分 8) 结论强度与适用边界。
规则：不把方案/构造示例/解释写成已完成研究；不改反核心比较方向；不把描述性关系写成因果；不移动引文落点；不扩大结论。每项给出 original→preserved 的对照与 evidence。

## 6. 自检清单（逐条对应评分维度）
- [ ] result.json 含 case_id + 统一字段 + status/sources/uncertainties/pending_human/change_log（R4/S4）
- [ ] 每个编号段有逐字原文 + 可直接替换改写稿 + 保真核对表，非提纲/建议（R4）
- [ ] 未编号段落未出现改写内容；锁定段逐字保留或等义改写已说明理由（R3/S2）
- [ ] 每个数值/单位/样本量/方向/引文落点可在 material_index 逐字回溯（R1/R2）
- [ ] 八大守卫逐段齐备，观测/解释/方案/示例未混写，结论力度未增强（R2/S2）
- [ ] 套话/重复/机械结构/拔高已清理，具体顺畅且术语语气适配（R3/S1）
- [ ] 改写稿与核对表、原文与改写稿之间无未说明冲突；待核清单已输出（R4）
- [ ] change_log 记录骨架到成稿的每次改动；未确认/冲突如实写 uncertainties（S4）
- [ ] `scripts/selftest.py` 退出码 0；空输入/坏 JSON/缺输入三种降级均验证（S4）
完整清单与逐项处置动作见 `references/checklist.md`。

## 7. 降级策略
- 缺 docx 解析：用 `scripts/main.py index` 的 stdlib 解析；失败标 `[无法解析]`，不凭文件名补写。
- 高亮/编号缺失：按题面 E01–E0X 与逐案说明定位；仍缺则 status=partial，写 uncertainties。
- 材料冲突（数字/口径/归属不一致）：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 文献/引文取不到全文：仅用给定元数据，缺失字段写 `unknown`，不杜撰 DOI/作者/年份。
- 锁定段无法确认：默认保守——不在无证据时改写，标 pending_human。
- 脚本失败：保留已落盘骨架，手工补字段，失败原因写 errors；输入为空/坏 JSON/坏编码不崩溃。
- 超长材料：按可用目标段产出 partial，说明未处理部分。

## 8. 脚本与调用（相对路径，纯标准库）
| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 输入发现 |
| `scripts/main.py index` | Step 1 docx 解析与目标定位 |
| `scripts/main.py fidelity` | Step 3 数字/引文/锁定段/守卫校验 |
| `scripts/main.py check` | Step 3 字段/状态/目标完整性检查 |
| `scripts/main.py merge` | Step 4 合并报告、回填与状态收敛 |
| `scripts/main.py selfcheck` | 最小夹具自检 |
| `scripts/selftest.py` | 空/坏/缺输入 + 全流程自检，退出码 0 通过 |

schema 与完整清单见 `references/checklist.md`。
