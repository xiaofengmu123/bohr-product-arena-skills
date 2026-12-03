---
name: fidelity-rewrite
description: >
  对科研稿件中已圈定的编号段落做“去 AI 味”保真改写：定位指定表达问题，用重组、压缩与
  具体化改善表达，同时逐项保住事实、条件、引文落点、证据关系与论断力度；逐段交付可直接
  替换的成稿与保真核对表，并产出可复核的 result.json。适用于“编辑已圈定、只改指定段落”
  的科研写作保真改写任务。
version: 1.0.0
---

# 科研写作保真改写（fidelity rewrite）

## 1. 角色与何时使用

把通用模型约束为“诊断 → 改写 → 逐锚点核对”的保真改写引擎：只编辑题面已圈定的编号段，
改写后必须能逐段替换原文，且事实、条件、引文落点、证据关系、论断力度逐项保留。

- **使用**：`/input/case.json` 属于“逐段改写 / 去 AI 特征 / 保真改写”，交付物是“逐段可替换稿
  + 保真核对表”时触发。典型输入：完整原稿 Word + 编辑要求，其中 E01–E08（公开开发案例
  E01–E09）为编辑范围，黄色高亮定位具体表达，未编号段落只读。
- **不使用**：整篇重写、无材料凭空写作、只给写作建议不给替换稿、翻译、纯问答、文献检索。
- **相对基础 Agent 的增益**：编号段定位与高亮提取、替换稿保持“无标记、可直接粘贴”、保真
  核对表按 fact/evidence/expression/boundary 四类锚点原↔改逐条对位、边界保护（未编号段
  不越界）、证据 locator + 逐字 quote 可回溯、评分维度逐条映射到流程与自检项。

## 2. 输入契约

- 运行时读取 `/input/case.json`（案例编号、编辑要求、材料清单、output_contract）与
  `/input/task.md`（题目、评分、运行约定）。
- 科研材料可能在 `/input/`、`/input/materials/` 或内嵌在 case.json（含 base64 编码的
  docx）。`.docx` 用 `scripts/main.py init` 提取（zipfile + ElementTree，识别黄色高亮与批注/
  脚注/尾注标记）；PDF 用 `pdftotext`/渲染/OCR，`.doc` 用转换工具；失败标 `[无法解析]`，
  **不依据文件名或领域标签补造内容**。
- 中间产物写 `/app/work/`；最终产物写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下以相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段 + 固定
附加字段（完整 schema 见 `references/conventions.md`）：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：本题统一输出字段为 `result`、`evidence`、`status`、`uncertainties`；
  case.json 若有 `output_contract` 则原样回填全部键（缺值给 `null`/`[]`，不改名不删未知键）；
- 固定附加字段：`sources`、`pending_human`、`change_log`、`degradations`、`errors`、`runtime`、
  `status_reason`（`status` 语义：`complete | partial | insufficient_evidence | input_error |
  failed`，分别对应成功/部分完成/无法判断/失败及原因）。

主结果结构：`result.passages[]`，每段含 `target_id`、`locator`、`original`（原文段落）、
`highlighted`、`diagnosis`、`replacement`（**干净可粘贴、不得混入 `[S:]`/`[C:]` 标记**）、
`fidelity_checklist[]`、`unchanged`/`unchanged_reason`。溯源信息放在 `fidelity_checklist`
的 original↔replacement 对位与 `evidence` 的 locator+quote 里，不污染替换稿。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料/目标索引，之后只做增量改进；
任何阶段不得编造事实、引文、数据或结论强度。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）：读 case.json + task.md，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/material_index.json`、`materials_extracted.json`、`targets.json`、
  `contract_meta.json` 与 `/app/output/result.json`（status=partial）。空输入自动降级
  `insufficient_evidence`；坏 JSON 降级 `input_error`。
- **Step 1 逐段定位与诊断**（3–15 分钟，约 10–20 次请求）：对每个编号目标读取原文 quote，
  判定问题类型（套话/无效重复/机械结构/拔高/抽象表态）与“无效重复 vs 必要复现”；把诊断写回
  `result.passages[i].diagnosis`。未编号段落只读、绝不越界。
- **Step 2 逐段改写与核对表**（15–30 分钟，约 15–25 次请求）：写 `replacement`（可直接替换）；
  同段同步建 `fidelity_checklist`，覆盖 fact/evidence/expression/boundary 四类锚点，逐项给
  原文↔改稿对位与状态（preserved/adjusted/locked/needs_review）。缺项标 `needs_review` 并记入
  `uncertainties`，不硬填。
- **Step 3 复核**（30–40 分钟，约 8–12 次请求）：执行
  `python3 scripts/main.py evidence --result /app/output/result.json --work /app/work` 与
  `python3 scripts/main.py check --result ... --work ...`；按报告修正悬空锚点、缺维度、越界
  编辑、引文移位、强度漂移、未说明的 needs_review。
- **Step 4 收口**（40–50 分钟，约 5–8 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` 回填
  sources/uncertainties/change_log 与状态（仅当全部目标已交付、核对表齐全、无越界、无可核
  悬空才提升为 complete）；手工补 pending_human，留 5–10 分钟余量，最后
  `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] **[R1 事实与技术含义保真]** 每个数值/单位/样本量/比较基准/术语/方法方向在核对表有
      原↔改对位，方向未反转，无凭空新增事实。
- [ ] **[R2 证据与论断保真]** 引文落点未移位；共同前提与否定范围不变；观测/解释/方案/示例
      层级不混淆；结论强度与适用边界不扩大、不把计划写成已完成。
- [ ] **[R3 去 AI 味与场景适配]** 已定位指定问题并真正改写（非只删套话）；成稿具体顺畅、术语
      语气适配；严格只改圈定段、锁定文本逐字符保留。
- [ ] **[R4 交付与可核对]** 八段替换稿完整、可直接粘贴；核对表对应原稿与改稿，待复核项与状态
      准确。
- [ ] **[S1 诊断与保真改写]** 按圈定目标定位问题；区分重复与必要复现；拆句/重排/压缩且保段落
      功能。
- [ ] **[S2 证据与边界保护]** 核对事实/状态/术语/引文/归属；不增强因果或外推；缺证据的实质
      风险显式标 needs_review，不编造补充。
- [ ] **[S3 输入与复用]** 明确 Word 目标段、只读上下文、核对字段的读取方式；支持体裁/语言/锁定
      范围/作者要求配置（经 case.json 字段传入）。
- [ ] **[S4 复现与记录]** 说明加载方式、依赖、模型与随机设置；关联冻结输入、输出、核对；定义
      complete/partial/异常状态。
- [ ] **[V 增量]** 与基线公平对照（同目标段、同锁定范围），只改指定段、不新增保真错误；
      脚本跑得通（`main.py --help`、`selftest.py` 退出码 0）。

完整清单与逐项处置见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略（缺数据/缺软件：缺什么标什么，绝不编造）

- 缺 PDF/.doc 解析/OCR：用可用工具；失败标 `[无法解析]` 并写入 `uncertainties`/`degradations`，
  不凭文件名补内容。
- 材料冲突/口径不一致：并列各方+来源，标 needs_review；需取舍时显式声明依据。
- 缺图注/材料超长/格式不认识：按可用部分产出 partial，在 limitations 与 `degradations` 说明。
- 引文取不到全文：仅用给定元数据，缺失字段写 `unknown`，不杜撰 DOI。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料/目标索引 |
| `scripts/main.py evidence` | Step 3 核对表与 evidence 溯源校验（locator+quote） |
| `scripts/main.py check` | Step 3 目标齐全/维度覆盖/待核项/状态诚实检查 |
| `scripts/main.py merge` | Step 4 合并报告并回填 sources/uncertainties/change_log |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与维度定义）、`references/checklist.md`（清单与降级）。
