---
name: scientific-faithful-rewrite
description: >
  在给定科研稿件（Word）上对已圈定的编号段落（E01—E08）做保真改写：先冻结每段的
  保护点（事实/数字/单位、引文与归属、术语定义、论断强度、证据关系），再按编辑目标
  清理 AI 式套话、无效重复、机械结构与拔高，逐段交付可直接替换的改写稿与保真核对表，
  并把未报告、冲突、权限与适用边界显式写入 uncertainties。核心保证：只改圈定段落、
  保护点逐字存活、缺证据不编造、每段可回溯可复核。适用于科研写作中的"保真改写"子任务。
version: 2.1.0
---

# 科研写作｜保真改写（faithful rewrite）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"先冻结、再改写、终核对"的保真改写引擎：不改研究内容，只改表达。

- **何时使用**：`/input/case.json` 的任务是科研稿件保真改写，输入含带编号目标段（E01—E08）
  的 Word 原稿与逐段编辑要求，产物是逐段可替换文本 + 保真核对表。
- **不使用**：纯文献检索、无材料凭空写作、整篇重写、非科研文体、与改写无关的问答。
- **相对基础 Agent 的增益**：保护点冻结（freeze）→ locator + 逐字 quote 证据映射 →
  逐段改写 → 确定性程序核对数字/引文/锁定文本 → 降级与不确定性显式化。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与
  `/input/task.md`（题目、评分与运行约定）。
- 科研原稿为 Word（.docx），可能在 `/input/` 或 `/input/materials/` 等子目录，用
  `scripts/main.py init` 自动发现；目标段是编号 E01—E08（公开案例 E01—E09），黄色高亮
  定位具体表达，未编号段落不在编辑范围，**不得改动**。
- 若 case.json 含作者要求（输出语言、体裁、锁定范围、术语表、禁改清单），以其为准，
  不擅自扩大或缩小编辑范围。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = 题目 `output_contract` 全部字段 +
固定附加字段；未定义 `output_contract` 时默认 `case_id`、`result`、`evidence`、
`status`、`uncertainties`。

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省取 docx 文件名（C0X/P0X），再缺省 `unknown`；
- `result`：主结果，含 `deliverable`（指向 `/app/output/rewritten.md`）与 `passages`
  （每段：target / status / original / replacement / edit_goal / rationale / fidelity_checklist）；
- `evidence`：每条保护点与改动的来源（`locator` = `文件名::E0X` + 逐字 `quote`）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties`：未报告、冲突、权限与适用边界（逐项登记）；
- 附加字段：`sources`、`uncertainty`（结构化四项）、`pending_human`、`change_log`、
  `degradations`、`errors`、`runtime`。

另写可编辑 Markdown `/app/output/rewritten.md`（保留章节、逐段替换稿与核对表）；完整
schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 `result.json` 骨架与材料索引，之后只做增量改进；
任何阶段不得编造数据、数字、引文或结论。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/material_index.json`（含每段 `protection_points`，即冻结保护点）、
  `contract_meta.json`、`/app/output/result.json`（status=partial）。空输入自动降级
  `insufficient_evidence`，坏 JSON 自动 `input_error`。

- **Step 1 逐段冻结与诊断**（3–15 分钟，约 10–20 次请求）
  读 material_index 中每段原文与黄色高亮；逐段写明：编辑目标、需保留的事实/数字/单位、
  引文落点与归属、术语定义、论断强度（待验证/计划/初步/表明/证实）、证据关系；把无法
  确认处记为 `[待确认]`、`[冲突待确认]`，写入 result.json 的 `uncertainties`。

- **Step 2 逐段改写**（15–30 分钟，约 15–25 次请求）
  对每个 E0X 产出可直接替换的改写稿：拆句/重排/压缩无效重复、把抽象表态落到具体命题、
  去除机械结构，**保留段落功能**；每条改写配 fidelity_checklist（原稿→改稿、状态
  preserved/flagged）。已清楚的段可原样保留并写理由（如 C01 的 E01）。写完改写稿写入
  result.json 的 `result.passages` 并生成 `rewritten.md`。

- **Step 3 核对**（30–40 分钟，约 8–12 次请求）
  执行 `evidence` 核对保护点存活（数字/引文/引号术语逐字比对、新增强论断提示），再执行
  `check`（E01—E08 齐全、核对表存在、待核标记覆盖、外层字段齐全）；按报告修复悬空来源、
  缺保护点、缺段、缺核对表，但**不得靠删数字/引文蒙混**。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `merge` 合并 evidence/check 报告到 result.json（自动回填 uncertainties、change_log，
  无 error 且 deliverable 已产出时由 partial 升 complete）；手工补 pending_human 与
  limitations；留 5–10 分钟余量。最终 `python3 scripts/selftest.py` 退出码 0 后交付。

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/change_log
- [ ] 只改圈定段落：rewritten.md 中未编号段落原样、不越界不新增事实
- [ ] 每段保护点（数字/单位/样本量/引文/术语/论断强度）经 `evidence` 核对无 missing
- [ ] 每段有 fidelity_checklist（原稿↔改稿、状态准确、待复核项标注）
- [ ] E01—E08 齐全可直接粘贴，无缺段、无悬空来源 `[脚本 check]`
- [ ] 论断强度未升级：不把计划/示例/解释写成已完成研究，不把描述写成因果
- [ ] 摘要与结果、正文与核对表无未说明冲突；冲突标 `[冲突待确认]`
- [ ] 未确认/冲突/缺数据/缺软件已写入 uncertainties/pending_human/limitations，无编造
- [ ] change_log 从骨架到成稿留痕；status 与实际完成度一致
- [ ] `python3 scripts/selftest.py` 退出码 0

## 6. 降级策略（缺数据/缺软件：如实标注，不编造）

- 缺 docx 解析：用可用工具；失败把该段标 `[无法解析]`，不凭文件名/标签补内容；
- 找不到编号段/高亮：标 `[无法定位]`，原样保留该段并写理由，status=partial；
- 关键数字/引文无法核对：标 `[待确认]`，不猜测、不补写 DOI 或文献条目；
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据；
- 无充分把握改写某段：**宁可原样保留 + 理由，也不做可能漂移的改写**；
- 脚本运行失败：保留已落盘骨架，手工补字段，失败原因记入 `errors`；
- 空输入/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 + 保护点冻结 |
| `scripts/main.py evidence` | Step 3 保护点存活核对（数字/引文/术语） |
| `scripts/main.py check` | Step 3 目标段齐全/核对表/待核标记/外层字段 |
| `scripts/main.py merge` | Step 4 合并报告，回填 uncertainties/status |
| `scripts/selftest.py` | 最小夹具全流程自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）与 `references/checklist.md`（清单与降级）。
